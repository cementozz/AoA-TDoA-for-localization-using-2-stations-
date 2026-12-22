# Rehearsal and first field session

## Setup

Use a clean checkout. The commands below are run from its root. Python 3.12 on Linux x86-64 was the digital test host. See the [Windows field card](../TOMORROW_START_HERE.md) for updated launchers. Physical radios, remote hosts, LAN performance and RF remain unverified.

**Windows laptop** · Install Python 3.12, Git and a C++ compiler available as g++ or clang++ on PATH. From PowerShell run

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-digital.txt
.\.venv\Scripts\python.exe -m playwright install chromium
.\run_digital.bat
.\.venv\Scripts\python.exe -m digital.view
Start-Process .\rehearsal.local.html
```

In subsequent commands use the virtual environment's Python. Set DF_CHROMIUM to an existing browser executable if a managed laptop blocks the browser download. For the original desktop GUI also install requirements.txt. For the numbered launchers add python -m pip install platformio pyserial ziglang==0.14.1. For local Windows SDR reception install the matching SDRplay API, and build native/build.ps1 with Zig as described inside it. The archive's prebuilt DLL is excluded.

**Linux laptop or 64-bit Raspberry Pi receiver** · Create an environment with NumPy, SciPy and lora-phy. A Pi acting only as a station does not need Playwright. Install the SDRplay API matching the OS and device on the station. Confirm the hardware sample format and run the native build on that machine.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install numpy scipy lora-phy==0.3.0
sh native/build_linux.sh
python -m dfsys.station --help
```

On Linux for the full digital suite add requirements-digital.txt, g++ and Chromium as in the README. Use `python -m dfsys.central --simulate` for the original FSK simulation. The original B and T commands and run_df launchers are legacy FSK tools. The new v1 LoRa receiver has a separate server.

## Hardware preparation

Bring two dual-channel RSPduo receivers, two matched pairs with measured baselines, marked A/B cables, two computers or Pis, one target radio, B1, optional B2 and B3, antennas for all transmitters, USB power and data cables, a private LAN, offline installers and enough local disk. Bring a tape measure, heading reference, survey markers and a log of antenna heights. Measure cable order. Facing north, A is west and B east. Use B times conjugate A for phase. East should give positive phase. Report timing as arrival at RX2 minus RX1 at channel A.

Build only from firmware/lilygo_tx. Check the board identity first. The tested configuration is LilyGO lora32_v21. Set PLATFORMIO_CORE_DIR to a large writable directory if the user home has a small quota.

```sh
python -m pip install platformio
cd firmware/lilygo_tx
python -m platformio run -c digital.ini -e lora32_v21
```

No flash step is part of digital verification. Boot defaults to off in this revision. Only transmit under the lab's authorization with a verified local frequency, power, duty cycle and equipment. Monitor serial at 115200. Inspect settings with s and stop with o. Configure the same channel and an approved packet period on all units with f followed by MHz and p followed by milliseconds. Verify again with s. The v1 start commands for example run 42 are `V 1 1 42` for B1, `V 1 2 42` for B2 and `V 2 101 42` for the target. These commands enable periodic emissions immediately. Stagger starts and check for overlaps. The boards do not share a slot clock. Stop and re-stagger if they drift. Never assume the example channel or period is authorized. Legacy settings can persist, so check the board status every time.

## Capture, calibrate, validate

1. Run `python -m digital.prepare --init --seconds 30` on the laptop. This creates field.local.json only if absent. Edit stations as two [east,north] midpoints in metres, headings in degrees clockwise from true north, spacing in metres, beacons as [id,east,north] and calibration as the surveyed target point. Remove unused beacons. Change run ID for each trial and match the radios. Frequency is in Hz. The 869.525 MHz example comes from the archive. One profile uses one common channel. The search radius is 96 m from the station midpoint. Keep the test area inside it. Record estimates of phase_deg, sigma_ns and limit_ns from held-out measurements. Start with timing_enabled false.
2. Start `python -m digital.view --listen 0.0.0.0 --profile field.local.json` on a trusted isolated LAN. The interface is plain HTTP. Use the printed port on the laptop, enter the temporary key and press Connect. Restart the server to change profiles. Keep the key out of logs and Git. A changed server version requires stations to reconnect.
3. On each station run the following with its ID and the printed values. Use --serial if two receivers share one laptop. On a single machine use two terminal windows and distinct IDs. Do not use --simulate for this path.

```sh
python -m dfsys.station --central http://LAPTOP_IP:PORT --key TEMPORARY_KEY --id 1 --record recordings
python -m dfsys.station --central http://LAPTOP_IP:PORT --key TEMPORARY_KEY --id 2 --record recordings
```

4. Record a short sample first. Stop cleanly with Ctrl+C, allow the disk queue to drain and check both manifest.json files. The paired A/B stream uses 32 MB/s per station, 960 MB for 30 s, 115.2 GB per station per hour before overhead. Do not leave continuous recording on without budgeting space. With no RF, use the integrity-only check below on each local session folder. A complete file can still contain gaps. Inspect the gap list.
5. Start with B1 and a stationary target in known positions. Both receivers must decode identical run, boot and packet identifiers. Acquire at least four matched references spanning more than a second and five good subsequent target pairs. Verify phase sign and timing at all three signs of range difference. Keep the target role unchanged. Finish calibration in the live map while stationary. Record the last calibration sequence. Move to a **different** validation position and inspect the residuals. A receiver epoch change invalidates calibration. Repeat after any cable, gain, frequency, geometry or timing profile change.
6. Copy captures privately to the same machine. Supply the original profile and the two actual session paths. The replay command below assumes a single target boot with a final calibration sequence of 12. Replace 12 with the observed sequence. Without this option a profile with a calibration point remains in calibration. If the exact pair was missed, repeat the calibration. The offline HTML embeds data. Keep it private.

```sh
python -c "from digital.record import replay; print(sum(x.shape[1] for _,_,x in replay('RX1_SESSION')))"
python -m digital.view --profile field.local.json --replay RX1_SESSION RX2_SESSION --cal-through 12 --out replay.local.html
```

7. Enable timing only after validation supports the required discrimination. Record raw delay, bias, spread, misses and geometry. Keep the phase-only regions if timing fails. Compare B1 and B2 separately, interleaved and with one blocked. Test both sides of the baseline and difficult sectors. The [four-hour card](LoRa_Field_Plan.md) gives the sequence and fallback actions. Log ground truth separately with sequence, run, boot, station epochs, profile revision, cable order, equipment, changes and failure notes.

Review the acquisition diagnostics even if there is no position. Two separated regions are a valid result. Loss of direct path can still produce a convincing but wrong fit.
