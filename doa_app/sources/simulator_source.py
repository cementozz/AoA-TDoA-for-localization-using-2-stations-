"""
Software simulator of the RSPduo + LilyGO setup.

Lets you test the GUI, calibration and DoA math without hardware. It models:
  * a CW tone at +tone_offset (+ a few kHz of LilyGO crystal error, slowly drifting)
  * common transmitter phase noise
  * the geometric phase difference  k*d*sin(theta)  between the antennas
  * an UNKNOWN constant inter-tuner phase offset (``sim_hw_phase_deg``) and a
    small gain imbalance - this is what the 0-degree calibration must remove
  * independent receiver noise per channel
  * optional on/off beacon keying (100 ms on / 900 ms off, like the firmware)
  * the API delivering A and B in differently sized blocks (exercises the aligner)

The simulated angle can be changed live from the GUI.
"""

from __future__ import annotations

import threading
import time

import numpy as np

from .base import TwoChannelSource


class SimulatorSource(TwoChannelSource):
    name = "Simulator"

    def __init__(self, cfg):
        super().__init__(cfg)
        self._thread = None
        self._stop = threading.Event()
        self.rng = np.random.default_rng()
        self.measured_rate = 0.0

    def start(self):
        self.info = {"model": "Simulator", "serial": "SIM-0001", "api_version": None}
        self._stop.clear()
        self.aligner.reset()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self.running = True
        self.session_start = time.time()
        self.log(f"Simulator started: true angle {self.cfg.sim_angle_deg:+.1f} deg, hidden HW phase "
                 f"offset {self.cfg.sim_hw_phase_deg:.1f} deg")

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.0)
        self.running = False
        self.log("Simulator stopped")

    def _run(self):
        cfg = self.cfg
        fs = cfg.output_rate_hz
        chunk = 8192
        n_total = 0
        phase = 0.0
        pn = 0.0
        sample_num = 123456  # arbitrary start counter, like the API
        t_start = time.perf_counter()
        crystal_err = self.rng.uniform(-8e3, 8e3)
        while not self._stop.is_set():
            k = 2 * np.pi * cfg.tx_freq_hz / 299_792_458.0
            theta = np.deg2rad(cfg.sim_angle_deg)
            geo = k * cfg.spacing_m * np.sin(theta)
            hw = np.deg2rad(cfg.sim_hw_phase_deg)

            t_chunk = n_total / fs
            f = cfg.tone_offset_hz + crystal_err + 300.0 * np.sin(2 * np.pi * t_chunk / 20.0)
            n = np.arange(chunk, dtype=np.float32)
            t = t_chunk + n / fs
            pn_walk = pn + np.cumsum(self.rng.standard_normal(chunk, dtype=np.float32) * 0.01)  # TX phase noise
            lora = cfg.signal_bw_hz > 20e3
            if lora:
                # LoRa SF7 / BW125 up-chirps: f sweeps -62.5..+62.5 kHz in 1.024 ms,
                # each symbol starting at a pseudo-random frequency (the data).
                bw, ts = 125e3, 128 / 125e3
                sym = np.floor(t / ts).astype(np.int64)
                shift = ((sym * 2_654_435_761) % 128) / 128.0
                frac = (t / ts - sym + shift) % 1.0
                f_inst = f + (frac - 0.5) * bw
                dph = 2 * np.pi * f_inst / fs
                ph = phase + np.cumsum(dph) - dph[0] + pn_walk
                phase = float((phase + np.sum(dph)) % (2 * np.pi))
            else:
                ph = phase + np.float32(2 * np.pi * f / fs) * n + pn_walk
                phase = (phase + 2 * np.pi * f * chunk / fs) % (2 * np.pi)
            pn = float(pn_walk[-1])

            amp = np.float32(10 ** (cfg.sim_snr_db / 20.0) * 0.01)
            s = (amp * np.exp(1j * ph.astype(np.float32))).astype(np.complex64)
            if cfg.sim_burst:
                on_time = 0.06 if lora else 0.1       # ~60 ms LoRa packet / 100 ms CW beacon, every 1 s
                s *= ((t % 1.0) < on_time)
            sig = np.float32(0.01 / np.sqrt(2))
            nz = self.rng.standard_normal((4, chunk), dtype=np.float32) * sig
            a = s + (nz[0] + 1j * nz[1])
            b = np.complex64(0.93 * np.exp(1j * (geo + hw))) * s + (nz[2] + 1j * nz[3])

            # deliver A in one block and B in two uneven blocks (like real callbacks can)
            self.aligner.push(0, sample_num, a.astype(np.complex64))
            cut = 3000
            self.aligner.push(1, sample_num, b[:cut].astype(np.complex64))
            self.aligner.push(1, (sample_num + cut) % (1 << 32), b[cut:].astype(np.complex64))
            sample_num = (sample_num + chunk) % (1 << 32)
            n_total += chunk

            # pace to real time
            target = t_start + n_total / fs
            delay = target - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            elapsed = time.perf_counter() - t_start
            if elapsed > 0:
                self.measured_rate = n_total / elapsed
