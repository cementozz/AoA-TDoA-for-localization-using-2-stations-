"""
Minimal ctypes binding for the SDRplay API v3.x (written against the v3.15 spec).

Why ctypes instead of SoapySDR?
    * No compiler and no extra driver stack is needed - only the official
      SDRplay API installer, which puts ``sdrplay_api.dll`` on the system.
    * Full control over the RSPduo *Dual-Tuner* mode, where both tuners stream
      through ONE API instance with two callbacks (StreamA / StreamB). This is
      the only mode in which the two receive channels are sampled together.

Every structure below follows the "API Data Types" chapter of
"SDRplay API Specification v3.15". The ordering and the C types matter, because
ctypes computes the same padding/alignment as the MSVC compiler that built the
DLL. Enums are ``int`` (4 bytes) on Windows/MSVC.

Only the fields this project needs are written. To protect against a layout
mismatch with a different API version, ``RSPduoDevice`` re-reads several
documented default values after GetDeviceParams() and refuses to continue if
they look wrong (see ``_layout_self_check``).
"""

from __future__ import annotations

import ctypes as C
import os
import sys
from ctypes import (POINTER, Structure, Union, c_char, c_double, c_float, c_int,
                    c_short, c_ubyte, c_uint, c_ushort, c_void_p)

# --------------------------------------------------------------------------- #
# Constants (sdrplay_api.h)
# --------------------------------------------------------------------------- #
SDRPLAY_API_VERSION_SUPPORTED = 3.15
SDRPLAY_MAX_DEVICES = 16
SDRPLAY_MAX_SER_NO_LEN = 64

HW_IDS = {
    1: "RSP1",
    255: "RSP1A",
    2: "RSP2 / RSP2pro",
    3: "RSPduo",
    4: "RSPdx",
    6: "RSP1B",
    7: "RSPdxR2",
}
SDRPLAY_RSPduo_ID = 3

# Error codes (sdrplay_api_ErrT)
Success = 0
StartPending = 15
StopPending = 16

# Tuner select (sdrplay_api_TunerSelectT)
Tuner_Neither, Tuner_A, Tuner_B, Tuner_Both = 0, 1, 2, 3

# RSPduo modes (bit mask, sdrplay_api_RspDuoModeT)
RspDuoMode_Unknown = 0
RspDuoMode_Single_Tuner = 1
RspDuoMode_Dual_Tuner = 2
RspDuoMode_Master = 4
RspDuoMode_Slave = 8

# Bandwidth / IF enums
BW = {200: 200, 300: 300, 600: 600, 1536: 1536, 5000: 5000, 6000: 6000, 7000: 7000, 8000: 8000}
IF_Zero, IF_0_450, IF_1_620, IF_2_048 = 0, 450, 1620, 2048
LO_Auto = 1
NORMAL_MIN_GR = 20

# AGC
AGC_DISABLE = 0

# Update reasons (sdrplay_api_ReasonForUpdateT) - only those we use
Update_None = 0x00000000
Update_Tuner_Gr = 0x00008000
Update_Tuner_Frf = 0x00020000
Update_Ctrl_Agc = 0x01000000
Update_Ctrl_OverloadMsgAck = 0x04000000
Update_Ext1_None = 0x00000000

# Events (sdrplay_api_EventT)
Event_GainChange = 0
Event_PowerOverloadChange = 1
Event_DeviceRemoved = 2
Event_RspDuoModeChange = 3
Event_DeviceFailure = 4
Overload_Detected = 0
Overload_Corrected = 1

HANDLE = c_void_p


# --------------------------------------------------------------------------- #
# Structures
# --------------------------------------------------------------------------- #
class DeviceT(Structure):
    _fields_ = [
        ("SerNo", c_char * SDRPLAY_MAX_SER_NO_LEN),
        ("hwVer", c_ubyte),
        ("tuner", c_int),               # sdrplay_api_TunerSelectT
        ("rspDuoMode", c_int),          # sdrplay_api_RspDuoModeT
        ("valid", c_ubyte),
        ("rspDuoSampleFreq", c_double),
        ("dev", HANDLE),
    ]


# ---- sdrplay_api_dev.h ---------------------------------------------------- #
class FsFreqT(Structure):
    _fields_ = [("fsHz", c_double), ("syncUpdate", c_ubyte), ("reCal", c_ubyte)]


class SyncUpdateT(Structure):
    _fields_ = [("sampleNum", c_uint), ("period", c_uint)]


class ResetFlagsT(Structure):
    _fields_ = [("resetGainUpdate", c_ubyte), ("resetRfUpdate", c_ubyte), ("resetFsUpdate", c_ubyte)]


class Rsp1aParamsT(Structure):
    _fields_ = [("rfNotchEnable", c_ubyte), ("rfDabNotchEnable", c_ubyte)]


class Rsp2ParamsT(Structure):
    _fields_ = [("extRefOutputEn", c_ubyte)]


class RspDuoParamsT(Structure):
    _fields_ = [("extRefOutputEn", c_int)]


class RspDxParamsT(Structure):
    _fields_ = [
        ("hdrEnable", c_ubyte),
        ("biasTEnable", c_ubyte),
        ("antennaSel", c_int),
        ("rfNotchEnable", c_ubyte),
        ("rfDabNotchEnable", c_ubyte),
    ]


class DevParamsT(Structure):
    _fields_ = [
        ("ppm", c_double),
        ("fsFreq", FsFreqT),
        ("syncUpdate", SyncUpdateT),
        ("resetFlags", ResetFlagsT),
        ("mode", c_int),                # sdrplay_api_TransferModeT
        ("samplesPerPkt", c_uint),
        ("rsp1aParams", Rsp1aParamsT),
        ("rsp2Params", Rsp2ParamsT),
        ("rspDuoParams", RspDuoParamsT),
        ("rspDxParams", RspDxParamsT),
    ]


# ---- sdrplay_api_tuner.h -------------------------------------------------- #
class GainValuesT(Structure):
    _fields_ = [("curr", c_float), ("max", c_float), ("min", c_float)]


class GainT(Structure):
    _fields_ = [
        ("gRdB", c_int),
        ("LNAstate", c_ubyte),
        ("syncUpdate", c_ubyte),
        ("minGr", c_int),
        ("gainVals", GainValuesT),
    ]


class RfFreqT(Structure):
    _fields_ = [("rfHz", c_double), ("syncUpdate", c_ubyte)]


class DcOffsetTunerT(Structure):
    _fields_ = [
        ("dcCal", c_ubyte),
        ("speedUp", c_ubyte),
        ("trackTime", c_int),
        ("refreshRateTime", c_int),
    ]


class TunerParamsT(Structure):
    _fields_ = [
        ("bwType", c_int),
        ("ifType", c_int),
        ("loMode", c_int),
        ("gain", GainT),
        ("rfFreq", RfFreqT),
        ("dcOffsetTuner", DcOffsetTunerT),
    ]


# ---- sdrplay_api_control.h ------------------------------------------------ #
class DcOffsetT(Structure):
    _fields_ = [("DCenable", c_ubyte), ("IQenable", c_ubyte)]


class DecimationT(Structure):
    _fields_ = [("enable", c_ubyte), ("decimationFactor", c_ubyte), ("wideBandSignal", c_ubyte)]


class AgcT(Structure):
    _fields_ = [
        ("enable", c_int),
        ("setPoint_dBfs", c_int),
        ("attack_ms", c_ushort),
        ("decay_ms", c_ushort),
        ("decay_delay_ms", c_ushort),
        ("decay_threshold_dB", c_ushort),
        ("syncUpdate", c_int),
    ]


class ControlParamsT(Structure):
    _fields_ = [
        ("dcOffset", DcOffsetT),
        ("decimation", DecimationT),
        ("agc", AgcT),
        ("adsbMode", c_int),
    ]


# ---- per-model tuner params ---------------------------------------------- #
class Rsp1aTunerParamsT(Structure):
    _fields_ = [("biasTEnable", c_ubyte)]


class Rsp2TunerParamsT(Structure):
    _fields_ = [
        ("biasTEnable", c_ubyte),
        ("amPortSel", c_int),
        ("antennaSel", c_int),
        ("rfNotchEnable", c_ubyte),
    ]


class RspDuoResetSlaveFlagsT(Structure):
    _fields_ = [("resetGainUpdate", c_ubyte), ("resetRfUpdate", c_ubyte)]


class RspDuoTunerParamsT(Structure):
    _fields_ = [
        ("biasTEnable", c_ubyte),
        ("tuner1AmPortSel", c_int),
        ("tuner1AmNotchEnable", c_ubyte),
        ("rfNotchEnable", c_ubyte),
        ("rfDabNotchEnable", c_ubyte),
        ("resetSlaveFlags", RspDuoResetSlaveFlagsT),
    ]


class RspDxTunerParamsT(Structure):
    _fields_ = [("hdrBw", c_int)]


class RxChannelParamsT(Structure):
    _fields_ = [
        ("tunerParams", TunerParamsT),
        ("ctrlParams", ControlParamsT),
        ("rsp1aTunerParams", Rsp1aTunerParamsT),
        ("rsp2TunerParams", Rsp2TunerParamsT),
        ("rspDuoTunerParams", RspDuoTunerParamsT),
        ("rspDxTunerParams", RspDxTunerParamsT),
    ]


class DeviceParamsT(Structure):
    _fields_ = [
        ("devParams", POINTER(DevParamsT)),
        ("rxChannelA", POINTER(RxChannelParamsT)),
        ("rxChannelB", POINTER(RxChannelParamsT)),
    ]


class ErrorInfoT(Structure):
    _fields_ = [
        ("file", c_char * 256),
        ("function", c_char * 256),
        ("line", c_int),
        ("message", c_char * 1024),
    ]


# ---- sdrplay_api_callback.h ---------------------------------------------- #
class GainCbParamT(Structure):
    _fields_ = [("gRdB", c_uint), ("lnaGRdB", c_uint), ("currGain", c_double)]


class PowerOverloadCbParamT(Structure):
    _fields_ = [("powerOverloadChangeType", c_int)]


class RspDuoModeCbParamT(Structure):
    _fields_ = [("modeChangeType", c_int)]


class EventParamsT(Union):
    _fields_ = [
        ("gainParams", GainCbParamT),
        ("powerOverloadParams", PowerOverloadCbParamT),
        ("rspDuoModeParams", RspDuoModeCbParamT),
    ]


class StreamCbParamsT(Structure):
    _fields_ = [
        ("firstSampleNum", c_uint),
        ("grChanged", c_int),
        ("rfChanged", c_int),
        ("fsChanged", c_int),
        ("numSamples", c_uint),
    ]


StreamCallback_t = C.CFUNCTYPE(None, POINTER(c_short), POINTER(c_short),
                               POINTER(StreamCbParamsT), c_uint, c_uint, c_void_p)
EventCallback_t = C.CFUNCTYPE(None, c_int, c_int, POINTER(EventParamsT), c_void_p)


class CallbackFnsT(Structure):
    _fields_ = [
        ("StreamACbFn", StreamCallback_t),
        ("StreamBCbFn", StreamCallback_t),
        ("EventCbFn", EventCallback_t),
    ]


# --------------------------------------------------------------------------- #
# DLL loading
# --------------------------------------------------------------------------- #
class SDRplayError(RuntimeError):
    pass


def _find_dll() -> str:
    """Locate sdrplay_api.dll the way the SDRplay spec recommends (registry)."""
    env = os.environ.get("SDRPLAY_API_DLL")
    if env and os.path.isfile(env):
        return env
    if sys.platform.startswith("win"):
        candidates = []
        try:
            import winreg
            for key in (r"SOFTWARE\SDRplay\Service\API", r"SOFTWARE\WOW6432Node\SDRplay\Service\API"):
                try:
                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
                        inst, _ = winreg.QueryValueEx(k, "Install_Dir")
                        candidates.append(os.path.join(inst, "x64", "sdrplay_api.dll"))
                except OSError:
                    pass
        except ImportError:
            pass
        candidates.append(r"C:\Program Files\SDRplay\API\x64\sdrplay_api.dll")
        for c in candidates:
            if os.path.isfile(c):
                return c
        raise SDRplayError(
            "sdrplay_api.dll not found. Install the SDRplay API 3.15 for Windows from "
            "https://www.sdrplay.com/api/ (see README.md, step 1), or set the "
            "SDRPLAY_API_DLL environment variable to the DLL path.")
    for c in ("/usr/local/lib/libsdrplay_api.so.3", "/usr/local/lib/libsdrplay_api.so"):
        if os.path.exists(c):
            return c
    raise SDRplayError("libsdrplay_api.so not found - install the SDRplay API for Linux.")


class SDRplayAPI:
    """Thin wrapper that loads the DLL and declares the function prototypes."""

    def __init__(self, dll_path: str | None = None):
        path = dll_path or _find_dll()
        if sys.platform.startswith("win"):
            # The DLL may depend on other DLLs in its own folder.
            os.add_dll_directory(os.path.dirname(path))
        self.path = path
        self.lib = C.CDLL(path)
        L = self.lib
        proto = {
            "sdrplay_api_Open": (c_int, []),
            "sdrplay_api_Close": (c_int, []),
            "sdrplay_api_ApiVersion": (c_int, [POINTER(c_float)]),
            "sdrplay_api_LockDeviceApi": (c_int, []),
            "sdrplay_api_UnlockDeviceApi": (c_int, []),
            "sdrplay_api_GetDevices": (c_int, [POINTER(DeviceT), POINTER(c_uint), c_uint]),
            "sdrplay_api_SelectDevice": (c_int, [POINTER(DeviceT)]),
            "sdrplay_api_ReleaseDevice": (c_int, [POINTER(DeviceT)]),
            "sdrplay_api_GetErrorString": (C.c_char_p, [c_int]),
            "sdrplay_api_GetLastError": (POINTER(ErrorInfoT), [POINTER(DeviceT)]),
            "sdrplay_api_DebugEnable": (c_int, [HANDLE, c_int]),
            "sdrplay_api_GetDeviceParams": (c_int, [HANDLE, POINTER(POINTER(DeviceParamsT))]),
            "sdrplay_api_Init": (c_int, [HANDLE, POINTER(CallbackFnsT), c_void_p]),
            "sdrplay_api_Uninit": (c_int, [HANDLE]),
            # reason enums contain 0x80000000 -> pass as unsigned 32-bit
            "sdrplay_api_Update": (c_int, [HANDLE, c_int, c_uint, c_uint]),
        }
        for name, (res, args) in proto.items():
            fn = getattr(L, name)
            fn.restype = res
            fn.argtypes = args

    # Convenience --------------------------------------------------------- #
    def err_str(self, err: int) -> str:
        s = self.lib.sdrplay_api_GetErrorString(err)
        return s.decode(errors="replace") if s else f"error {err}"

    def check(self, err: int, what: str):
        if err != Success:
            detail = ""
            try:
                info = self.lib.sdrplay_api_GetLastError(None)
                if info:
                    detail = " | " + info.contents.message.decode(errors="replace")
            except Exception:
                pass
            raise SDRplayError(f"{what} failed: {self.err_str(err)} (code {err}){detail}")

    def open(self):
        self.check(self.lib.sdrplay_api_Open(), "sdrplay_api_Open")

    def close(self):
        self.lib.sdrplay_api_Close()

    def version(self) -> float:
        v = c_float(0.0)
        self.check(self.lib.sdrplay_api_ApiVersion(C.byref(v)), "sdrplay_api_ApiVersion")
        return round(v.value, 2)

    def get_devices(self) -> list[DeviceT]:
        arr = (DeviceT * SDRPLAY_MAX_DEVICES)()
        n = c_uint(0)
        self.lib.sdrplay_api_LockDeviceApi()
        try:
            self.check(self.lib.sdrplay_api_GetDevices(arr, C.byref(n), SDRPLAY_MAX_DEVICES),
                       "sdrplay_api_GetDevices")
        finally:
            self.lib.sdrplay_api_UnlockDeviceApi()
        return [arr[i] for i in range(n.value)]


def describe_device(d: DeviceT) -> dict:
    """Human readable summary of an enumerated device."""
    modes = []
    if d.hwVer == SDRPLAY_RSPduo_ID:
        for bit, name in ((RspDuoMode_Single_Tuner, "Single-Tuner"), (RspDuoMode_Dual_Tuner, "Dual-Tuner"),
                          (RspDuoMode_Master, "Master"), (RspDuoMode_Slave, "Slave")):
            if d.rspDuoMode & bit:
                modes.append(name)
    return {
        "serial": d.SerNo.decode(errors="replace"),
        "hwVer": int(d.hwVer),
        "model": HW_IDS.get(int(d.hwVer), f"unknown (hwVer={d.hwVer})"),
        "tuners_mask": int(d.tuner),
        "rspduo_modes_available": modes,
        "valid": int(d.valid),
        "dual_tuner_capable": d.hwVer == SDRPLAY_RSPduo_ID and bool(d.rspDuoMode & RspDuoMode_Dual_Tuner),
    }
