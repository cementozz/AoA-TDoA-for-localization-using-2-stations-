"""
SDRplay RSPduo source in Dual-Tuner mode.

Hardware facts this module relies on (SDRplay RSPduo datasheet + API spec 3.15):
  * The RSPduo is the ONLY SDRplay model with two tuners. Other models (RSP1A,
    RSP1B, RSP2, RSPdx...) have one tuner; their extra antenna ports are just
    RF switches, so they can NOT receive on two antennas at the same time.
  * Dual-Tuner mode = "two simultaneous receive streams from both tuners using
    low IF mode and bandwidth limited to 1.536 MHz maximum". Both tuners are
    clocked from the same 24 MHz reference (TCXO or external), so the two IQ
    streams are frequency-locked and sampled by the same ADC clock.
  * Antenna inputs: Tuner 1 = "Tuner 1 50 ohm" SMA -> stream A -> antenna 1
                    Tuner 2 = "Tuner 2 50 ohm" SMA -> stream B -> antenna 2
  * Each tuner has its own LO synthesiser, so there is an UNKNOWN but constant
    phase offset between the two channels. SDRplay does not specify that this
    offset is repeatable after a re-tune or restart -> that is exactly what the
    0-degree calibration measures and removes, and why the GUI asks you to
    re-check the calibration after the stream (re)starts.
  * AGC is disabled and both tuners get identical, fixed gain settings: any gain
    change alters the analogue phase response, which would bias the measurement.
"""

from __future__ import annotations

import ctypes as C
import os
import threading
import time
from collections import deque

import numpy as np

from .. import sdrplay_api as sa
from ..config import PROJECT_ROOT
from .base import TwoChannelSource


_RING_DLL = None


def _load_ring_dll():
    """Load native/rspduo_ring.dll (Windows) or rspduo_ring.so (Linux / Raspberry Pi).
    Returns None if unavailable."""
    global _RING_DLL
    if _RING_DLL is not None:
        return _RING_DLL
    import sys
    name = "rspduo_ring.dll" if sys.platform.startswith("win") else "rspduo_ring.so"
    path = os.path.join(PROJECT_ROOT, "native", name)
    if not os.path.isfile(path):
        return None
    try:
        lib = C.CDLL(path)
    except OSError:
        return None
    u64, i32 = C.c_uint64, C.c_int
    for name, res, args in (("ring_wpos", u64, [i32]), ("ring_rec_w", u64, [i32]),
                            ("ring_cb_count", u64, [i32]), ("ring_i", C.c_void_p, [i32]),
                            ("ring_q", C.c_void_p, [i32]), ("ring_rec", C.c_void_p, [i32]),
                            ("ring_samples", C.c_uint32, []), ("ring_rec_count", C.c_uint32, []),
                            ("ring_rec_size", C.c_uint32, []), ("ring_reset", None, [])):
        fn = getattr(lib, name)
        fn.restype, fn.argtypes = res, args
    lib.ring_i.restype = C.POINTER(C.c_int16)
    lib.ring_q.restype = C.POINTER(C.c_int16)
    _RING_DLL = lib
    return lib


class RSPduoSource(TwoChannelSource):
    name = "SDRplay RSPduo (Dual-Tuner)"

    def __init__(self, cfg):
        super().__init__(cfg)
        self.api: sa.SDRplayAPI | None = None
        self.device: sa.DeviceT | None = None
        self.params = None
        self._cbs = None              # keep ctypes callback objects alive!
        self._rate_t0 = None
        self._rate_n = 0
        self.measured_rate = 0.0
        self._q = deque()                        # raw packets: callback -> worker thread
        self._stop_evt = threading.Event()
        self._worker_thread = None
        self.cb_samples = [0, 0]                 # samples received in the callbacks (diagnostics)
        self._ring = None                        # native ring-buffer DLL (preferred path)

    # ------------------------------------------------------------------ #
    def start(self):
        cfg = self.cfg
        self.api = api = sa.SDRplayAPI()
        api.open()
        try:
            ver = api.version()
            self.info["api_version"] = ver
            if abs(ver - sa.SDRPLAY_API_VERSION_SUPPORTED) > 1e-3:
                self.log(f"WARNING: API {ver:.2f} installed, binding written for "
                         f"{sa.SDRPLAY_API_VERSION_SUPPORTED:.2f}. A layout self-check runs next.")

            # --- find and select an RSPduo in Dual-Tuner mode ------------- #
            api.lib.sdrplay_api_LockDeviceApi()
            try:
                arr = (sa.DeviceT * sa.SDRPLAY_MAX_DEVICES)()
                n = C.c_uint(0)
                api.check(api.lib.sdrplay_api_GetDevices(arr, C.byref(n), sa.SDRPLAY_MAX_DEVICES),
                          "GetDevices")
                found = [arr[i] for i in range(n.value)]
                if not found:
                    raise sa.SDRplayError("No SDRplay device found. Check the USB cable and that "
                                          "the 'SDRplay API Service' is running.")
                duo = None
                want = str(getattr(cfg, "device_serial", "") or "").strip()
                for i in range(n.value):
                    if arr[i].hwVer == sa.SDRPLAY_RSPduo_ID:
                        if want and sa.describe_device(arr[i])["serial"] != want:
                            continue
                        duo = arr[i]
                        break
                if duo is None and want:
                    seen = ", ".join(sa.describe_device(arr[i])["serial"] for i in range(n.value)
                                     if arr[i].hwVer == sa.SDRPLAY_RSPduo_ID) or "none"
                    raise sa.SDRplayError(f"RSPduo S/N {want} not found (free RSPduos: {seen}). "
                                          "Check the USB cable, or it is already in use by another program.")
                if duo is None:
                    models = ", ".join(sa.describe_device(d)["model"] for d in found)
                    raise sa.SDRplayError(
                        f"Found: {models}. Simultaneous two-antenna reception needs an RSPduo "
                        "(the only SDRplay model with two tuners). See README section "
                        "'Hardware limitations'.")
                if not duo.rspDuoMode & sa.RspDuoMode_Dual_Tuner:
                    raise sa.SDRplayError(
                        "RSPduo found but Dual-Tuner mode is not available (it is probably "
                        "open in another program, e.g. SDRuno/SDR++ as master). Close it and retry.")
                duo.tuner = sa.Tuner_Both
                duo.rspDuoMode = sa.RspDuoMode_Dual_Tuner
                duo.rspDuoSampleFreq = float(cfg.adc_rate_hz)
                api.check(api.lib.sdrplay_api_SelectDevice(C.byref(duo)), "SelectDevice")
                self.device = duo
            finally:
                api.lib.sdrplay_api_UnlockDeviceApi()

            self.info.update(sa.describe_device(self.device))
            self.log(f"Selected {self.info['model']} S/N {self.info['serial']} in Dual-Tuner mode")

            # --- parameters ------------------------------------------------ #
            pp = C.POINTER(sa.DeviceParamsT)()
            api.check(api.lib.sdrplay_api_GetDeviceParams(self.device.dev, C.byref(pp)),
                      "GetDeviceParams")
            if not pp or not pp.contents.rxChannelA or not pp.contents.rxChannelB:
                raise sa.SDRplayError("GetDeviceParams returned NULL channel parameters "
                                      "(Dual-Tuner mode needs rxChannelA and rxChannelB).")
            self.params = pp.contents
            self._layout_self_check()
            self._apply_params()

            # --- callbacks + start ------------------------------------------ #
            # Preferred: native C stream callbacks (native/rspduo_ring.dll) that never take
            # the Python GIL. Fallback: Python callbacks (loses samples under CPU load).
            self._ring = _load_ring_dll()
            if self._ring is not None:
                self._ring.ring_reset()
                cb_a = sa.StreamCallback_t(C.cast(self._ring.streamA, C.c_void_p).value)
                cb_b = sa.StreamCallback_t(C.cast(self._ring.streamB, C.c_void_p).value)
                worker = self._native_worker
                self.info["stream_path"] = "native C callbacks"
            else:
                cb_a = sa.StreamCallback_t(lambda *a: self._stream_cb(0, *a))
                cb_b = sa.StreamCallback_t(lambda *a: self._stream_cb(1, *a))
                worker = self._worker
                self.info["stream_path"] = "Python callbacks (fallback)"
                self.log("WARNING: native/rspduo_ring.dll not found - using Python callbacks, "
                         "samples will be lost under load")
            cb_e = sa.EventCallback_t(self._event_cb)
            fns = sa.CallbackFnsT(cb_a, cb_b, cb_e)
            self._cbs = (cb_a, cb_b, cb_e, fns)
            self.aligner.reset()
            self._q.clear()
            self._stop_evt.clear()
            self._worker_thread = threading.Thread(target=worker, daemon=True)
            self._worker_thread.start()
            api.check(api.lib.sdrplay_api_Init(self.device.dev, C.byref(fns), None), "Init")
        except Exception:
            self._teardown()
            raise
        self.running = True
        self.session_start = time.time()
        self.log(f"Streaming: RF {cfg.center_freq_hz/1e6:.4f} MHz, fs {cfg.adc_rate_hz/1e6:g} MHz, "
                 f"IF {cfg.if_khz} kHz, BW {cfg.bw_khz} kHz, gRdB {cfg.gain_reduction_db}, "
                 f"LNA {cfg.lna_state}")

    def _layout_self_check(self):
        """Read documented defaults back; catches a struct-layout mismatch early."""
        a = self.params.rxChannelA.contents.tunerParams
        ok = (1e3 <= a.rfFreq.rfHz <= 2.1e9 and 0 <= a.gain.gRdB <= 59 and a.gain.LNAstate <= 27
              and a.bwType in (0, 200, 300, 600, 1536, 5000, 6000, 7000, 8000)
              and a.ifType in (-1, 0, 450, 1620, 2048))
        if self.params.devParams:
            ok = ok and 1e5 <= self.params.devParams.contents.fsFreq.fsHz <= 1.2e7
        if not ok:
            raise sa.SDRplayError(
                "Parameter structure self-check failed (rfHz=%.0f gRdB=%d bw=%d if=%d). The installed "
                "API version does not match this binding - install SDRplay API 3.15."
                % (a.rfFreq.rfHz, a.gain.gRdB, a.bwType, a.ifType))

    def _apply_params(self):
        cfg = self.cfg
        if self.params.devParams:
            dp = self.params.devParams.contents
            dp.fsFreq.fsHz = float(cfg.adc_rate_hz)
            dp.ppm = float(cfg.ppm_correction)
        for ch in (self.params.rxChannelA.contents, self.params.rxChannelB.contents):
            t = ch.tunerParams
            t.rfFreq.rfHz = float(cfg.center_freq_hz)
            t.bwType = int(cfg.bw_khz)
            t.ifType = int(cfg.if_khz)
            t.loMode = sa.LO_Auto
            t.gain.gRdB = int(cfg.gain_reduction_db)
            t.gain.LNAstate = int(cfg.lna_state)
            t.gain.minGr = sa.NORMAL_MIN_GR
            c = ch.ctrlParams
            c.agc.enable = sa.AGC_DISABLE              # fixed gain -> stable phase
            c.dcOffset.DCenable = 1
            c.dcOffset.IQenable = 1
            if int(cfg.decimation) > 1:
                c.decimation.enable = 1
                c.decimation.decimationFactor = int(cfg.decimation)
                c.decimation.wideBandSignal = 0
            else:
                c.decimation.enable = 0
                c.decimation.decimationFactor = 1
            ch.rspDuoTunerParams.biasTEnable = 0

    # ------------------------------------------------------------------ #
    # Callbacks (run on the API's thread)
    # ------------------------------------------------------------------ #
    def _stream_cb(self, ch, xi, xq, params, num, reset, ctx):
        # Runs on the API thread for every USB packet of each tuner - keep it minimal:
        # copy the raw int16 I and Q arrays and hand them to the worker thread.
        try:
            first = params.contents.firstSampleNum if params else 0
            self.cb_samples[ch] += num
            self._q.append((ch, int(first), C.string_at(xi, 2 * num), C.string_at(xq, 2 * num), bool(reset)))
        except Exception as e:  # never let an exception escape into the C thread
            self.log(f"stream callback error: {e}")

    def _native_worker(self):
        """
        Drains the native ring buffers (filled by the C callbacks in rspduo_ring.dll).

        For each channel the packet log (firstSampleNum, length, reset) is split into
        runs of contiguous samples; each run is converted to complex64 in one numpy
        operation and pushed to the A/B aligner.
        """
        R = self._ring
        cap = int(R.ring_samples())
        ncap = int(R.ring_rec_count())
        rec_dtype = np.dtype([("pos", "<u8"), ("first", "<u4"), ("n", "<u4"), ("reset", "<u4"), ("pad", "<u4")])
        assert rec_dtype.itemsize == R.ring_rec_size()
        I = [np.ctypeslib.as_array(R.ring_i(ch), shape=(cap,)) for ch in (0, 1)]
        Q = [np.ctypeslib.as_array(R.ring_q(ch), shape=(cap,)) for ch in (0, 1)]
        recs = [np.frombuffer((C.c_char * (ncap * rec_dtype.itemsize)).from_address(int(R.ring_rec(ch))),
                              dtype=rec_dtype) for ch in (0, 1)]
        scale = np.float32(1.0 / 32768.0)
        mod = 1 << 32
        rd = [0, 0]                      # next packet record to read, per channel
        MAX_REC = 4096                   # per channel per pass (~0.5 s) so A and B advance together

        while not self._stop_evt.is_set():
            idle = True
            for ch in (0, 1):
                w = int(R.ring_rec_w(ch))
                if w == rd[ch]:
                    continue
                idle = False
                if w - rd[ch] > ncap:                       # packet log overrun
                    rd[ch] = w
                    self.aligner.reset()
                    self.log("Ring overrun (processing too slow) - buffers resynchronised")
                    continue
                end = min(w, rd[ch] + MAX_REC)
                idx = np.arange(rd[ch], end) % ncap
                r = recs[ch][idx].copy()                     # snapshot of the records
                # samples older than one ring length have been overwritten
                if int(R.ring_wpos(ch)) - int(r["pos"][0]) > cap:
                    rd[ch] = w
                    self.aligner.reset()
                    self.log("Ring overrun (processing too slow) - buffers resynchronised")
                    continue
                if np.any(r["reset"]):
                    self.aligner.reset()
                    self.log("API reported stream reset - buffers cleared")
                # split into runs of contiguous sample numbers
                firsts = r["first"].astype(np.int64)
                ns = r["n"].astype(np.int64)
                brk = np.flatnonzero((firsts[1:] != (firsts[:-1] + ns[:-1]) % mod) | (r["reset"][1:] != 0)) + 1
                starts = np.concatenate([[0], brk])
                stops = np.concatenate([brk, [len(r)]])
                for s0, s1 in zip(starts, stops):
                    p0 = int(r["pos"][s0])
                    n = int(ns[s0:s1].sum())
                    o = p0 % cap
                    if o + n <= cap:
                        i, q = I[ch][o:o + n], Q[ch][o:o + n]
                    else:
                        k = cap - o
                        i = np.concatenate([I[ch][o:], I[ch][:n - k]])
                        q = np.concatenate([Q[ch][o:], Q[ch][:n - k]])
                    data = np.empty(n, dtype=np.complex64)
                    data.real = i * scale
                    data.imag = q * scale
                    self.aligner.push(ch, int(firsts[s0]), data)
                    if ch == 0:
                        self._rate_n += n
                rd[ch] = end
            self.cb_samples = [int(R.ring_wpos(0)), int(R.ring_wpos(1))]
            now = time.perf_counter()
            if self._rate_t0 is None:
                self._rate_t0, self._rate_n = now, 0
            elif now - self._rate_t0 >= 1.0:
                self.measured_rate = self._rate_n / (now - self._rate_t0)
                self._rate_t0, self._rate_n = now, 0
            if idle:
                time.sleep(0.005)

    def _worker(self):
        """
        (Fallback path) Converts raw packets to complex64 and aligns A/B by sample number.

        In Dual-Tuner mode the API delivers 252 samples per callback per tuner, i.e.
        ~7800 packets/s per channel at 2 MS/s. Handling them one by one in Python is too
        slow, so consecutive packets (contiguous firstSampleNum) are merged into one
        large block per channel before conversion and alignment.
        """
        scale = np.float32(1.0 / 32768.0)
        mod = 1 << 32

        def flush(seg):
            ch, first, bi, bq = seg
            i = np.frombuffer(b"".join(bi), dtype=np.int16)
            q = np.frombuffer(b"".join(bq), dtype=np.int16)
            data = np.empty(len(i), dtype=np.complex64)
            data.real = i * scale
            data.imag = q * scale
            self.aligner.push(ch, first, data)
            return len(i)

        while not self._stop_evt.is_set():
            n_pk = len(self._q)
            if n_pk == 0:
                time.sleep(0.003)
                continue
            segs = [None, None]          # open segment per channel: [ch, first, [i bytes], [q bytes]]
            nxt = [None, None]
            done_a = 0
            for _ in range(n_pk):
                ch, first, bi, bq, reset = self._q.popleft()
                if reset:
                    for s in segs:
                        if s:
                            flush(s)
                    segs, nxt = [None, None], [None, None]
                    self.aligner.reset()
                    self.log("API reported stream reset - buffers cleared")
                n = len(bi) // 2
                if n == 0:
                    continue
                s = segs[ch]
                if s is not None and nxt[ch] == first:
                    s[2].append(bi)
                    s[3].append(bq)
                else:
                    if s is not None:
                        k = flush(s)
                        done_a += k if ch == 0 else 0
                    segs[ch] = [ch, first, [bi], [bq]]
                nxt[ch] = (first + n) % mod
            for s in segs:
                if s is not None:
                    k = flush(s)
                    done_a += k if s[0] == 0 else 0

            now = time.perf_counter()
            if self._rate_t0 is None:
                self._rate_t0, self._rate_n = now, 0
            else:
                self._rate_n += done_a
                if now - self._rate_t0 >= 1.0:
                    self.measured_rate = self._rate_n / (now - self._rate_t0)
                    self._rate_t0, self._rate_n = now, 0
            backlog = len(self._q)
            if backlog > 20000:          # > ~2.5 s behind: drop the backlog rather than lag
                self._q.clear()
                self.aligner.reset()
                self.log(f"Processing fell behind ({backlog} packets) - backlog dropped")

    def _event_cb(self, event_id, tuner, params, ctx):
        try:
            if event_id == sa.Event_PowerOverloadChange:
                kind = params.contents.powerOverloadParams.powerOverloadChangeType
                idx = 0 if tuner == sa.Tuner_A else 1
                self.overload[idx] = kind == sa.Overload_Detected
                self.log(f"Tuner {'A' if idx == 0 else 'B'}: ADC overload "
                         f"{'DETECTED - increase gain reduction' if self.overload[idx] else 'cleared'}")
                # The API requires the overload message to be acknowledged.
                self.api.lib.sdrplay_api_Update(self.device.dev, tuner, sa.Update_Ctrl_OverloadMsgAck,
                                                sa.Update_Ext1_None)
            elif event_id == sa.Event_GainChange:
                g = params.contents.gainParams
                self.info[f"gain_{'A' if tuner == sa.Tuner_A else 'B'}_dB"] = round(g.currGain, 1)
            elif event_id == sa.Event_DeviceRemoved:
                self.log("DEVICE REMOVED")
                self.running = False
            elif event_id == sa.Event_DeviceFailure:
                self.log("DEVICE FAILURE reported by API")
        except Exception as e:
            self.log(f"event callback error: {e}")

    # ------------------------------------------------------------------ #
    def _update_both(self, reason: int):
        for t in (sa.Tuner_A, sa.Tuner_B):
            self.api.check(self.api.lib.sdrplay_api_Update(self.device.dev, t, reason, sa.Update_Ext1_None),
                           "Update")

    def set_gain(self, gain_reduction_db: int, lna_state: int):
        self.cfg.gain_reduction_db, self.cfg.lna_state = int(gain_reduction_db), int(lna_state)
        if not self.running:
            return
        for ch in (self.params.rxChannelA.contents, self.params.rxChannelB.contents):
            ch.tunerParams.gain.gRdB = int(gain_reduction_db)
            ch.tunerParams.gain.LNAstate = int(lna_state)
        self._update_both(sa.Update_Tuner_Gr)
        self.log(f"Gain set: gRdB={gain_reduction_db} LNA={lna_state} (re-check calibration)")

    def set_frequency(self, center_hz: float):
        if not self.running:
            return
        for ch in (self.params.rxChannelA.contents, self.params.rxChannelB.contents):
            ch.tunerParams.rfFreq.rfHz = float(center_hz)
        self._update_both(sa.Update_Tuner_Frf)
        self.aligner.reset()
        self.session_start = time.time()  # LO re-lock -> phase offset may have changed
        self.log(f"Retuned to {center_hz/1e6:.4f} MHz - recalibrate!")

    def stop(self):
        self.running = False
        self._teardown()
        self.log("Stopped")

    def _teardown(self):
        api = self.api
        if api is None:
            return
        self._stop_evt.set()
        try:
            if self.device is not None:
                if self._cbs is not None:
                    api.lib.sdrplay_api_Uninit(self.device.dev)
                api.lib.sdrplay_api_ReleaseDevice(C.byref(self.device))
        finally:
            api.close()
            self.api = None
            self.device = None
            self._cbs = None
