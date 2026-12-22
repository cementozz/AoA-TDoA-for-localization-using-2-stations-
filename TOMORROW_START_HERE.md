# 23 December • LoRa v1 field card

**Keep the first four channels of IQ even if the screen stays blank.** Run the numbered Windows files in this folder. Leave the old `run_df_*` and transmitter `B` / `T` presets for FSK diagnostics. The 03 browser is synthetic. Only 05 serves live data.

**First sequence** 00 → 04 → 05 → 08 on one PC, or 06 and 07 on separate PCs → 09 twice → 10. For transmitter setup use 11 and 12 below. Start with one beacon and timing off. No need to rerun 01 (full tests) or 02 (synthetic rehearsal) during radio time.

## 1 • Wire and survey with transmitters off

| Action | Pass | If it fails |
|---|---|---|
| Label two RSPduos RX1 and RX2. On each, fit two identical vertical monopoles with matched 50 Ω feeds. Facing the surveyed front, connect left A to Tuner 1 **50 Ω SMA**, right B to Tuner 2 SMA. Leave Hi-Z unused. For north, A west and B east. | Four marked antenna paths, fixed geometry, similar heights, straight cables. | Trace cables end to end. Record swaps, then repeat calibration. |
| Connect each receiver with a USB data cable matching its USB-B socket to a powered laptop port or its own station computer. Prefer separate direct ports. Close other SDR apps. Run **00** with one attached, then both. | API 3.15, native library, correct serial(s) and Dual-Tuner available. Label serials privately. Expect two local or one per remote computer. | Try another data cable/port and check the service below. A green software check with zero devices is insufficient. |
| Mark a common local origin. Survey east and north in metres at each pair midpoint. Measure centre-to-centre spacings, broadside headings clockwise from true north and height. Prefer different east and north offsets, clear paths and both fronts north. Survey B1, a calibration target point and separate validation points. | Two distinct midpoints at least 1 m apart. Test positions within 96 m of their average. | Recheck units and front direction. Avoid station coordinates as target points and symmetric layouts when possible. |
| Run **04**. Save `field.local.json` in Notepad as UTF-8. Close editor. Check printed settings again in 05. | Geometry validates, IDs unique, timing false. | Repair JSON commas, brackets and decimal points. Existing files are preserved. Copy previous surveys privately before editing. |

**Every initial number is an example.** Replace `stations` with [[E1,N1],[E2,N2]], `headings` with [h1,h2] degrees and `spacing` with metres, either one number or [d1,d2]. Use `beacons` as [[ID,E,N]] for B1, add a row per surveyed B2/B3. Remove unused rows. `target` is a distinct integer ID, `run` a new positive experiment number, `calibration` the target's [E,N]. Set `frequency` to the common approved carrier in Hz. The SDR centre is automatically 175000 Hz higher. Set `phase_deg` to phase uncertainty in degrees, `sigma_ns` to the timing uncertainty floor and `limit_ns` to the maximum usable combined uncertainty. Keep `timing_enabled` at JSON `false`. Select a private recording directory on **each** receiving host at launch.

## 2 • Confirm each transmitter before using it

1. Read the PCB revision, radio marking, frequency band and pin map against `firmware/lilygo_tx/include/board_pins.h`. The build is for **LoRa32 V2.1 / T3 V1.6.x with SX1276**. If different or uncertain, stop before upload. Attach the correct band antenna to each board before powering. Treat old firmware as potentially transmitting on boot. Use a supervised RF-safe setup and confirm authorization first.
2. Connect one LilyGO at a time with a USB **data** cable matching the board. Identify the new USB COM port in Device Manager or 00. Bluetooth COM ports do not count. Mark each board and port. **11** builds only and should finish SUCCESS. If a board needs this firmware, close serial monitors and use the following **only after confirming board, port and permission to replace its firmware**. Replace COM_NUMBER with the actual COM name such as COM9.

   ```powershell
   Set-Location firmware\lilygo_tx
   ..\..\.venv\Scripts\python.exe -m platformio run -c digital.ini -e lora32_v21 -t upload --upload-port COM_NUMBER
   Set-Location ..\..
   ```

3. Open **12** for each board, 115200 baud. Opening a port may reset it. Send one command per line, Enter after each. Send `o` then `s`. Expect OFF, correct chip, carrier, power and period. If silent check the port, cable and driver. If chip init fails stop and verify the pin map. Use `f<MHz>`, `p<milliseconds>` and `+` / `-` while OFF, then `s`. Settings can persist. Ctrl+] exits the monitor. Closing the monitor alone does **not** reliably stop RF.
4. **Do not issue V until the receivers are recording and the lab approves the frequency, antenna, power and duty cycle.** Each packet occupies approximately 51.456 ms. Check allowed cadence per transmitter. If allowed airtime cannot sustain fresh references, preserve IQ and report unavailable calibration. Never shorten the period beyond permission.

| Example run 42 only | Effect on Enter | Confirm with `s` |
|---|---|---|
| `V 1 1 42` | Starts B1 | role 1, ID 1, run 42 |
| `V 1 2 42` | Starts optional B2 | role 1, ID 2 |
| `V 1 3 42` | Starts optional B3 | role 1, ID 3 |
| `V 2 101 42` | Starts target, including calibration | role 2, ID 101 |
| `o` then `s` | Stops RF | OFF |

Change all run numbers together. Stagger starts with guard time, then watch for drift and collisions. Each new V changes boot ID and resets sequence. Use one target boot per replay session.

## 3 • Connect and save the first 30 seconds

| Step | Pass | If it fails |
|---|---|---|
| Start **05** on the central laptop. Review settings and type `SURVEYED` only after measuring. Enter for local, or `LAN` for remote hosts on an isolated trusted network. Enter the temporary key in the new browser tab and press Connect. | Live experimental page, initially awaiting references. Keep console open. | Open `http://127.0.0.1:8090` with the actual printed port. Use the new key after each restart. |
| **A** Two local radios • run **08**, enter port, key and both distinct serials in RX order. **B** Separate Windows hosts • run **06** on RX1 and **07** on RX2, use the central Wi-Fi/Ethernet IPv4, port and key. **C** Pi • see below. | Both show online, approximately 2 MS/s after warm-up, no overload, no growing gaps. | Verify serial mapping, wired or private Wi-Fi route, firewall and VPN LAN access. Start both within the same recording window. |
| Choose a local private drive, 30 seconds and Enter for DSP + IQ. Leave the default `recordings` if space permits. Wait for both Recording paths before starting authorized staggered B1 and target. A quiet capture still tests continuity. | Each station writes `RX1` or `RX2` and a fresh session folder. Allow 0.96 GB per station plus margin. | If overloaded repeat with `RAW` to bypass DSP. No decoder or fix is expected in RAW. Keep 05 running for initial configuration. |
| After timeout, wait for **Recording closed** on both. Stop RF with `o` and check `s`. For longer trials choose 0 and stop each receiver once with Ctrl+C. | Both manifests closed. Never kill the window while draining. | If interrupted, retain every file separately and repeat into a fresh folder. |
| Run **09** for each session folder containing `manifest.json`. Type y to list decoded keys. | Complete, nonempty, zero drops/gaps, about 30 s, matching role, ID, run, boot and sequence across stations for each paired packet. | Broken hash, missing block or discontinuity means repeat. Valid IQ without packets remains valuable. Save the original. |
| Copy both session folders privately to one host. Run **10**, RX1 then RX2. Leave calibration sequence blank for initial inspection. | Matched keys and a private replay page, possibly still calibrating. | No matched targets means inspect 09 on both. Match the same run and time window. |

**Pi receiver** • Prepare on each actual 64-bit station before use. Install its supported SDRplay API and verify the service. In the project root run the following, changing the URL and using ID 2 on RX2. The key is prompted. Replace the storage root with a fast disk. A Pi deployment needs its own build and throughput check.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install numpy scipy lora-phy==0.3.0
sh native/build_linux.sh
python -m dfsys.station --require-lora --central http://LAPTOP_IP:PORT --id 1 --record recordings/RX1 --seconds 30
```

Use the same revision on all computers. Remote Windows hosts need their own environment, SDRplay API and native DLL. See [installation](docs/START.md). Only allow the printed port on the private network. The key travels over plain HTTP. Keep the network isolated. Never publish keys, serials, frame exports, profiles, survey notes or IQ.

## 4 • Calibrate and validate during a new uninterrupted recording

1. **Phase only** • Start with one B1 row and timing off. Start 05 and receivers again. Budget 3.84 GB per minute for both. Leave time to move. Keep all transmitters stationary during each measurement. Watch decoded/rejected counts, latest keys under diagnostics, overload and sample gaps. Both receivers must hear the same beacon. Require four recent matched reference pairs over at least one second, newest within 2.6 s. If unavailable, check IDs, freshness and line of sight.
2. **Target** • Place the target at `calibration`. Use the same target role. Watch the calibration count reach at least five stable pairs. Save frame JSON with the last matched sequence and boot, then press **Finish calibration** while fresh packets arrive. Check for Corrections committed and subsequent phase results. If a new pair arrived before the click, identify the exact boundary from consecutive saved sequences or repeat. Phase spread above 0.25 rad fails. Recheck cables, direct paths, timing of transmissions and stability. A restart, gap or receiver timeout requires recalibration.
3. **Independent checks** • Move to a different surveyed point. For north-facing pairs an eastward source should have positive **corrected** B relative to A phase. Compare `phase` radians in frame JSON, not the uncorrected raw phase row. If reversed, check A/B and heading, restart and recalibrate. Visit front and rear positions and near endfire. Keep both angle branches and all green 95% regions. Record withheld and wrong fixes. Never average mirror candidates.
4. **Timing validation while off** • Save delay and uncertainty at separate points nearer A1, nearer A2 and near equal range. Compare with `(distance to A2 − distance to A1) / 0.299792458` ns, distances in metres. A is half a spacing to the left of the surveyed front. Nearer A1 means positive. Log signed errors, mean bias, scatter, p95, misses and drift across trials. Check field uncertainty against competing delays. For unbiased Gaussian errors, roughly gap/3.29 or better is needed for 95% nearest-choice accuracy between two exact candidates. A 15.7 ns gap demands about 4.8 ns. If bias, scatter, reflections or sign are suspect, stay phase only.
5. **Hybrid** • Only after independent validation set measured uncertainties and `timing_enabled` true. Restart server and receivers and repeat calibration. Require delay spread at most 35 ns during calibration. Expect RX2 − RX1 and purple band only when uncertainty and physical bounds pass. If timing is excluded, inspect the reason and retain phase regions. A tight band can still be biased.
6. **Multiple beacons** • Compare B1 alone, B2 alone, then both with different surveyed paths and staggered starts. Change rows and restart between configurations. Keep total reference airtime comparable. Check used IDs and deliberately stop one with `o` to observe fallback. If two disagree, isolate each. A third beacon is optional. There are always exactly two receivers.
7. **Preserve evidence** • Stop each transmitter and verify OFF. Stop receivers cleanly. Save a private copy of the exact profile, antenna/cable sketch, ground truth by sequence, run and boot IDs, last calibration sequence, timestamps, failures and frame JSON. Run 09 twice, then 10 with the final matched calibration sequence for that boot. Verify validation results and copy the entire run to a second disk. Recheck the copy. If the calibration boundary is missing or the session restarted, inspect without committing and repeat calibration. Keep originals untouched.

## Emergency checks

| Symptom | Immediate response |
|---|---|
| API missing or no device | In Services check SDRplay API Service. Use the [official API](https://sdrplay.com/hardware-api/) if missing. Check USB data cable, power and direct port. Run 00 again. |
| Occupied | Close SDR applications and previous stations cleanly. Check assigned serials. Restart the service only after other captures finish. |
| Missing DLL | Distinguish vendor x64 DLL from `native\rspduo_ring.dll`. With the prepared venv activated run `powershell -ExecutionPolicy Bypass -File native\build.ps1` and rerun 00. |
| No USB COM port | Confirm bridge model in Device Manager. Use only its matching [Silicon Labs](https://www.silabs.com/software-and-tools/usb-to-uart-bridge-vcp-drivers) or [WCH](https://www.wch-ic.com/downloads/CH341SER_ZIP.html) driver. Check data cable and close other monitors. |
| No packets / CRC failures | Verify V mode, approved carrier, SF7 BW125 CR4/5, private sync 0x12, explicit header, CRC, antenna and run. Separate overlapping packets. Check overload, SNR and rejected count. Keep RAW. |
| High CFO | Search is ±4500 Hz. Check actual frequencies, oscillator warm-up and offsets. Keep IQ if outside range. |
| No matches | Compare 09 outputs by full key. Check station IDs, common run, same boot, recording overlap, network drops and gaps. |
| Unstable phase / timing | Fix cables and mounts, remove obstructions, compare individual beacons, repeat stationary calibration. Leave timing off if unreliable. |
| Ambiguous | Keep both regions and move to surveyed checks on both sides. A matching CRC does not rule out an echo. |
| GUI offline | Check 05 is open, correct printed URL, Connect, temporary key and private LAN settings. A new server needs a new key at both stations. |
| Recording failed | Check free space and write permissions, choose a faster local disk, close heavy programs, repeat for 30 s in RAW mode. Do not edit completion markers. |

[Readiness report](HARDWARE_READINESS_REPORT.md) · [Four-hour plan](docs/LoRa_Field_Plan.md) · [Known limitations](docs/FINDINGS.md)
