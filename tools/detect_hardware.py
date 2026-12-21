"""
Step 1 of the setup: identify the SDRplay hardware and check that it can do
simultaneous, phase-coherent two-antenna reception.

    .venv\\Scripts\\python tools\\detect_hardware.py

It (1) looks for SDRplay USB devices in Windows (VID 0x1DF7), (2) loads the
SDRplay API, (3) enumerates the devices through the API and reports the exact
model, serial number and available RSPduo modes, and (4) prints a verdict.
"""

from __future__ import annotations

import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from doa_app import sdrplay_api as sa  # noqa: E402

# USB product IDs used by SDRplay (vendor 0x1DF7)
USB_PIDS = {
    "2500": "RSP1", "3000": "RSP1A", "3010": "RSP2 / RSP2pro", "3020": "RSPduo",
    "3030": "RSPdx", "3050": "RSP1B", "3060": "RSPdxR2",
}

VERDICT = {
    "RSPduo": "OK - two independent tuners. Dual-Tuner mode gives two simultaneous, frequency-locked "
              "IQ streams (both tuners use the same 24 MHz reference). Suitable for this DoA system.",
}
SINGLE = ("NOT SUITABLE for simultaneous two-antenna reception: this model has ONE tuner. Extra antenna "
          "ports (if any) are an RF switch, so only one antenna is received at a time. See README "
          "'Hardware limitations' for valid alternatives.")


def usb_scan():
    if not sys.platform.startswith("win"):
        return []
    ps = ("Get-CimInstance Win32_PnPEntity | Where-Object { $_.DeviceID -match 'VID_1DF7' } | "
          "ForEach-Object { $_.DeviceID + '|' + $_.Status + '|' + $_.Name }")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True,
                             text=True, timeout=60).stdout
    except Exception as e:
        print(f"  (USB scan failed: {e})")
        return []
    found = []
    for line in out.splitlines():
        if "VID_1DF7" not in line.upper():
            continue
        dev_id, status, name = (line.split("|") + ["", ""])[:3]
        pid = dev_id.upper().split("PID_")[1][:4] if "PID_" in dev_id.upper() else "?"
        found.append((pid, USB_PIDS.get(pid, "unknown SDRplay PID"), status, name))
    return found


def main():
    print("=== 1. USB scan (Windows PnP, vendor 0x1DF7 = SDRplay) ===")
    usb = usb_scan()
    if not usb:
        print("  no SDRplay USB device seen")
    for pid, model, status, name in usb:
        print(f"  PID {pid} -> {model:15s} driver status: {status or '?'}  {name}")
        if status and status.upper() != "OK":
            print("    -> status not OK: the SDRplay API/driver is probably not installed yet.")

    print("\n=== 2. SDRplay API ===")
    try:
        api = sa.SDRplayAPI()
    except Exception as e:
        print(f"  {e}")
        print("\nInstall the SDRplay API (README step 1) and run this tool again.")
        return 1
    print(f"  DLL: {api.path}")
    try:
        api.open()
    except Exception as e:
        print(f"  {e}\n  Is the 'SDRplay API Service' running? (services.msc)")
        return 1
    try:
        ver = api.version()
        print(f"  API version: {ver:.2f}  (binding written for {sa.SDRPLAY_API_VERSION_SUPPORTED:.2f})")
        print("\n=== 3. Devices reported by the API ===")
        devs = api.get_devices()
        if not devs:
            print("  none (plug the SDR in, or close other SDR programs that are using it)")
        ok = False
        for i, d in enumerate(devs):
            info = sa.describe_device(d)
            print(f"  Dev{i}: model={info['model']}  hwVer={info['hwVer']}  serial={info['serial']}")
            if info["model"] == "RSPduo":
                print(f"         RSPduo modes available now: {', '.join(info['rspduo_modes_available']) or 'none'}")
                if info["dual_tuner_capable"]:
                    ok = True
                    print("         Dual-Tuner mode AVAILABLE")
                else:
                    print("         Dual-Tuner mode NOT available right now - another program is probably "
                          "using the RSPduo (close SDRuno / SDR++ / SDR# and retry).")
            print("  Verdict: " + VERDICT.get(info["model"], SINGLE))
        print("\n=== 4. Result ===")
        print("  READY for two-antenna DoA." if ok else "  NOT ready - see messages above.")
        return 0 if ok else 2
    finally:
        api.close()


if __name__ == "__main__":
    sys.exit(main())
