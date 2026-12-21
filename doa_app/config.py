"""
Central configuration (loaded from / saved to ``config.json`` in the project root).

All frequencies in Hz, distances in metres, angles in degrees.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields

C_LIGHT = 299_792_458.0
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(PROJECT_ROOT, "config.json")
CALIBRATION_PATH = os.path.join(PROJECT_ROOT, "calibration", "calibration.json")


@dataclass
class Config:
    # ---------------- RF / transmitter ----------------
    # Centre frequency of the LilyGO's LoRa packets (must match its firmware).
    # 869.525 MHz: away from the other lab LilyGOs on 868.1 MHz (outside the 600 kHz IF filter).
    tx_freq_hz: float = 869.525e6
    # The SDR is tuned slightly below the carrier so the tone lands at +tone_offset
    # inside the baseband (keeps it away from 0 Hz and from any residual DC/LO leakage).
    # 150 kHz keeps a 125 kHz LoRa signal (+ crystal error) clear of 0 Hz and inside the
    # 600 kHz IF filter (+/-300 kHz).
    tone_offset_hz: float = 150e3
    search_span_hz: float = 40e3         # +/- window around the expected centre (LilyGO crystal error)
    signal_bw_hz: float = 150e3          # bandwidth integrated around the detected signal:
                                         #   150e3 for LoRa BW125 packets (default), 2e3 for a CW carrier

    # ---------------- Antenna array -------------------
    # Physical spacing between the two antenna phase centres. ``None`` -> lambda/2 at tx_freq.
    antenna_spacing_m: float | None = None
    invert_angle: bool = False           # flip the sign convention (antenna 1 <-> antenna 2)

    # ---------------- RSPduo settings -----------------
    # Dual-Tuner mode supports only these low-IF combinations (SDRplay API spec 3.15):
    #   fs = 6 MHz, IF = 1.620 MHz, BW <= 1.536 MHz  -> API down-converts, 2 MS/s out
    #   fs = 8 MHz, IF = 2.048 MHz, BW <= 1.536 MHz  -> API down-converts, 2 MS/s out
    adc_rate_hz: float = 6e6
    if_khz: int = 1620
    bw_khz: int = 600                    # 200 / 300 / 600 / 1536 (narrower = less interference)
    decimation: int = 1                  # optional API decimation 1/2/4/8/16/32 (1 = off)
    gain_reduction_db: int = 40          # IF gain reduction gRdB, 20..59 (same for both tuners)
    lna_state: int = 4                   # LNA state 0..9 (same for both tuners)
    ppm_correction: float = 0.0

    # ---------------- DSP ----------------
    fft_size: int = 4096                 # FFT length used for the cross-spectrum (Welch)
    block_samples: int = 65536           # samples per DoA estimate (per channel)
    update_rate_hz: float = 10.0         # GUI/estimator refresh rate
    min_snr_db: float = 12.0             # gate: ignore segments below this SNR
    min_coherence: float = 0.85          # gate: ignore estimates with lower |coherence|
    smoothing: float = 0.25              # EMA factor (block-level estimator, CLI/tests only)

    # ---------------- Packet-level estimation (robust against moving people) --------
    # Every transmitted packet (or CW burst) becomes ONE measurement; the displayed angle
    # is a robust average over the last avg_packets packets with outlier rejection.
    packet_gap_s: float = 0.15           # a packet ends after this much time without valid blocks
    packet_min_blocks: int = 2           # ignore "packets" shorter than this (spikes)
    avg_packets: int = 5                 # packets in the robust average (GUI: "Average over")
    packet_max_age_s: float = 120.0      # older packets are not used
    outlier_deg: float = 40.0            # packets further than this from the median phase are rejected

    # ---------------- Calibration ----------------
    calibration_seconds: float = 8.0     # block-level calibration (CLI/tests): minimum duration
    calibration_min_blocks: int = 10
    calibration_packets: int = 6         # packet-level calibration (GUI): packets to collect
    calibration_timeout_s: float = 180.0 # give up if not enough packets arrive in this time
    calibration_max_std_deg: float = 20.0  # reject a calibration whose phase spread is larger
    calibration_max_age_min: float = 5.0   # warn after this: the inter-tuner phase drifts within a run

    # ---------------- Source -----------------
    source: str = "rspduo"               # "rspduo" or "simulator"
    sim_angle_deg: float = 20.0          # simulator only
    sim_hw_phase_deg: float = 73.0       # simulator: unknown inter-tuner phase offset
    sim_snr_db: float = 25.0
    sim_burst: bool = True               # simulate an on/off beacon like the LilyGO firmware
                                         # (the simulator sends LoRa chirps when signal_bw_hz > 20 kHz)

    # ---------------- Phone / web interface -----------------
    web_enabled: bool = True             # serve the phone page while the GUI is open
    web_port: int = 8080
    web_token: str = ""                  # access key in the phone URL ("" -> generated once and saved)

    # ------------------------------------------------------------------ #
    @property
    def wavelength_m(self) -> float:
        return C_LIGHT / self.tx_freq_hz

    @property
    def spacing_m(self) -> float:
        return self.antenna_spacing_m if self.antenna_spacing_m else self.wavelength_m / 2.0

    @property
    def center_freq_hz(self) -> float:
        return self.tx_freq_hz - self.tone_offset_hz

    @property
    def output_rate_hz(self) -> float:
        """Sample rate delivered by the API callbacks (after low-IF down-conversion)."""
        base = 2e6  # both 6 MHz/1.62 MHz and 8 MHz/2.048 MHz down-convert to 2 MS/s
        return base / max(1, int(self.decimation))

    # ------------------------------------------------------------------ #
    @classmethod
    def load(cls, path: str = CONFIG_PATH) -> "Config":
        cfg = cls()
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            names = {f.name for f in fields(cls)}
            for k, v in data.items():
                if k in names:
                    setattr(cfg, k, v)
        return cfg

    def save(self, path: str = CONFIG_PATH):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(asdict(self), f, indent=2)

    def save_fields(self, names, path: str = CONFIG_PATH):
        """Update only the given settings in the file, keeping everything else as it is on disk."""
        data = asdict(Config.load(path))
        mine = asdict(self)
        for n in names:
            data[n] = mine[n]
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
