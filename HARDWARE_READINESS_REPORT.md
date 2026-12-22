# Hardware readiness • 22 December 2026

**Ready for a controlled capture. Radio performance remains unverified.** [Open tomorrow's field card](TOMORROW_START_HERE.md). Connect the two receivers first, run **00 → 04 → 05 → 08** on one laptop and keep timing disabled. For separate Windows receivers use **06** and **07**. Record 30 seconds, check each folder with **09**, then replay both with **10**.

## Decision checklist

| Component | Status | Evidence or next action |
|---|---|---|
| Repository | PASS | Clean main clone at 6147f8046c7d13a90b6591f395c28997754c7a70 matched remote. Ancestry and git fsck passed. |
| Windows environment | PASS | Windows 11 x64 build 26300, 12 logical CPUs. Git 2.55.0.windows.5. Retained Python 3.13. Added managed CPython 3.12.16 and project .venv via uv 0.14.0. |
| Python dependencies | PASS | Both requirements files installed. pip check clean. [Full Windows package list](docs/windows-lock.txt). |
| PlatformIO and C/C++ | PASS | PlatformIO 6.2.0, Zig 0.14.1 compiled the native C library and host C++ tests. ESP32 cross-toolchain installed. |
| LilyGO build | PASS | espressif32 6.10.0, RadioLib 7.8.1, lora32_v21. 22,776 B RAM and 351,041 B flash. Rebuild succeeded through 11. No upload or transmission. |
| SDRplay software | PASS | Service running. Opened x64 API 3.15 and enumerated zero devices. All 39 measured structure sizes/offsets agreed with the installed headers. |
| Native receiver DLL | PASS | Compiled, loaded and exercised both exported callbacks with synthetic I/Q including a 32-bit counter wrap. |
| Regression and resume | PASS | [M0–M6 log](results/full/RUN.md). Final **87 passed**, no skipped tests. All seven checkpoints reverified. |
| Three waveform rehearsals | PASS | [Case results](results/full/field_rehearsal.jsonl). Identical replay outputs with chunks of 15,643 and 65,536 samples. |
| Simulation and loopback GUI | PASS | Opened **03**. Visually inspected resolved and mirror frames. Browser covered six scenarios, live API, station health, stale target, lost heartbeat and restart. |
| Field profile | PASS | Local example initialized without overwrite. Explicit false timing, separate target point, editable survey and one or two spacing values. Confirm measurements in 04. |
| Launcher preparation | PASS | Files 00–12 provided. Tested 00–03 and 11 directly. Exercised profile validation, 05 cancel, 06/07 with injected input and real HTTP, 08 command assembly, 09/10 with synthetic IQ and 12 rejection of unknown port. |
| Capture and replay software | PASS | Both synthetic stations sustained 32 MB/s each in capture-only mode. Verified 1.92 GB total with exact values, indices, hashes and zero gaps. |
| Offline Python cache | PASS | 48 Windows wheels including pip, 261,634,560 bytes. No-index dry run resolved all 47 locked dependencies. Local Chromium headless shell 161.0.8219.4, ESP32 tools and RadioLib cached on this laptop. |
| Optional CP210x offline driver | BLOCKED | Vendor returned HTTP 403 twice. WCH ch343ser driver present. COM5–8 were Bluetooth only. Confirm the actual bridge before installing anything. |
| GitHub backup | PASS | Verified [code and test checkpoint 94e508a](https://github.com/cementozz/AoA-TDoA-for-localization-using-2-stations-/commit/94e508a443569377c8a362e73a12718c24c4eb37) against origin/main. The documentation checkpoint follows it. |
| 90% usable-sector objective | FAIL | [Hybrid north-facing study](results/full/m1/validation.csv) reached 52.63% of all attempts within 10 m. Only 22/36 near, 10/36 middle and 0/36 far sectors met 90%. |
| Physical receivers and deployment | HARDWARE REQUIRED | Check serials, simultaneous USB streams, actual rates, overload, continuity, sign, disk throughput with decoding, real LAN and Pi hosts. |
| Board boot, RF and field accuracy | HARDWARE REQUIRED | Identify board and USB bridge, confirm off state, verify authorized power and airtime, obtain board-generated packets, survey and validate phase and timing. |

## What was measured

The full-size campaign used seed 416. The final gate reruns all tests with a smaller simulation. Individual gates overlap the final suite.

| Gate | Tests passed | Observations |
|---|---:|---|
| M0 baseline | 12 | No private FSK config was present. Archived defaults are front-only with timing enabled. Live LoRa v1 uses a separate profile. |
| M1 geometry | 5 | 29 layouts screened, two finalists with 10,800 validation positions each. Parallel phase-only success 15.27%. Hybrid issued 642 fixes worse than 10 m. Nominal 95% region covered 92.30%. |
| M2 IQ | 4 | Counter wrap and jumps, corrupt/truncated/missing chunks, storage failure, replay and restart. Additional Windows regressions run in M6. |
| M3 PHY | 4 | Exact 16-byte vector, independent encoder, CRC/noise rejection, −3800 to +4000 Hz and −5 to +5 ppm clean test cases. Largest absolute fitted timing error 11.26 ns rounded up, synthetic only. |
| M4 fusion | 8 | Duplicate and reboot handling, disagreement, stale data, atomic calibration, phase-only operation and 27 echo trials. Blocked direct paths still passed with roughly 305 ns bias. |
| M5 integration | 3 | 240 observations, 60/60 paired in 60 virtual seconds. 9.84 s wall time, p95 processing 46.88 ms, peak one pending. This benchmark uses scheduled windows. |
| M6 full regression | 87 | 74.88 s pytest time. Includes all 81 earlier tests, five new field regressions and independent waveform coverage. |

| Synthetic exercise | Decoded per RX | Matched / calibration / validation | Result | Replay |
|---|---:|---|---|---|
| B1 timing on | 24 | 12 / 6 / 3 | Resolved at E 10 m, N 20 m | Exact |
| B1 + B2 timing on | 24 | 12 / 6 / 3 | Resolved at E 10 m, N 20 m | Exact |
| B1 + B2 timing off | 24 | 12 / 6 / 3 | Ambiguous, point withheld | Exact |

The additional 30-second experiment drove two separate native workers at 2 MS/s using synthetic 20,000-sample callbacks. RX1 wrote 2,927 blocks in 30.023 s, RX2 wrote 2,916 in 30.025 s. Each recovered 60 million samples per channel. This exercises the DLL, aligner, station, disk and readback. The real USB callback cadence, drivers, oscillator behavior and RF phase still require a physical session. Allow 64 MB/s combined, 3.84 GB per minute plus overhead. About 188.6 GB was free on the project drive during preflight. Use short runs first.

## Live path audit and corrections

- **Sampling** • `dfsys/station.py` selects both RSPduo tuners through `doa_app/sources/rspduo_source.py`, 6 MHz device clock, 1.620 MHz low IF, 1.536 MHz bandwidth, fixed 45 dB gain reduction, LNA state 4, AGC and bias tees off, API decimation 1. The expected output is 2 MS/s per tuner. `native/rspduo_ring.c` queues signed I/Q and counter metadata. `aligner.py` matches A/B by device counters. Reset generation now invalidates a session even if sample numbers remain continuous. Reads split at marked jumps.
- **Recording** • `digital/record.py` stores aligned, normalized complex64 A/B before the channelizer. Manifests carry device indices, epoch mapping, profile, gain, rate, session metadata, SHA-256 per block, completion and gaps. New checks reject changed raw indices and unmarked discontinuities. Complete alone does not guarantee continuity. The timer measures streaming wall time. Use 09 to check actual duration. Queue overflow or empty data fails closed. Protect originals if interrupted.
- **Signal path** • `dfsys/dsp.py` mixes the single shared carrier from −175 kHz relative to centre (nearest FFT bin), flat ±90 kHz with 15 kHz roll-off, overlap-save and decimation by eight to 250 kS/s. Energy detection opens the window. `digital/phy.py` uses chirp repetition, sync search within ±4.5 kHz, FFT bins, explicit header check, CRC and joint timing, carrier and sample-skew fitting. Timestamp is the first downchirp on A. The 4 μs output sample interval is distinct from estimator precision.
- **Compatibility** • SF7, 125 kHz, 4/5, preamble 8, sync 0x12, explicit header and payload CRC. Reviewed RadioLib SX127x sync constant and SF7 header setup. Host C++ matched `01 02 00 65 00 00 00 2A 12 34 56 78 00 00 00 7D`. The host command harness executed the actual V, s and o branches with no radio, checked three beacon profiles and target 101, and inspected setup order. Successful setup forces OFF before the loop. Old board firmware may behave differently.
- **Independent waveform** • [Fixed-profile calculation](tools/check_waveform.py) follows [gr-lora_sdr source at 862746d](https://github.com/tapparelj/gr-lora_sdr/tree/862746dd1cf635c9c8a4bfbaa2c3a0ec3a5306c9). A valid zero-padded packet initially decoded but failed quality with residual 0.391. The first 33 data symbols agreed. In the last block the receiver now uses the observed padding bits while preserving the CRC nibble and parity. Residual fell below 0.00008 on four clean vectors. The 0.26 cutoff remains unchanged. This calculation is independent of the lora-phy encoder. It does not certify the SX1276 waveform.
- **Calibration** • `digital/engine.py` matches validated version, role, ID, run, boot and sequence in compatible sessions. B times conjugate A gives raw phase. `geometry.py` uses surveyed midpoints and channel A timing. `references.py` subtracts known phase and RX2 minus RX1 propagation before estimating relative clock offset and drift. Four recent references with sufficient span and five stable calibration pairs are needed. Long gaps and a target reboot restart collection. Calibration commits together. Phase-only mode tolerates finite target timing scatter. Inconsistent reference paths can still suppress both measurements. High timing uncertainty or implausible delay excludes hybrid timing. The solver searches the full circle on a 1 m grid within 96 m, retaining alternative regions. No moving-target tracking is enabled.
- **Network and display** • `digital/stream.py` uses versioned reports, bounded sending and a 128-key pairing limit. `dfsys/central.py` serves the map. `digital/view.py` and `dfsys/web/lora.html` show both branches, forward intersections, signed uncertainty, region weights, calibration, counts, signal and gap diagnostics. Offline SNR is unavailable in scheduled examples. The mirror showed two 47.6% regions and no point. Heartbeat loss after three seconds clears stale state. A deliberate loopback outage produced Windows 10061, then the sender recovered after the same server and key returned. A new server key requires relaunch. Long packet-count imbalances or network loss can make live and raw replay histories diverge.
- **Deployment** • `digital/prepare.py` initializes the local timing-off example. The launcher asks for a recording root per host, keeping local paths outside the shared profile. 08 starts separate processes because each DLL has process-global rings. 05 defaults to loopback. LAN mode requires a trusted network. Wi-Fi and a VPN adapter were up, Ethernet disconnected during inspection. No firewall or VPN settings were changed. The Linux native build and Pi load remain to be tested on their intended machines.

## Reproduce from the repository root

Use Windows PowerShell. The prepared launchers already select the environment. The lock and wheel cache are for Windows x64 CPython 3.12. Use Linux packages on a Pi. The sibling wheel cache is local only. Python-Markdown 3.11.4 rendered the two local HTML guides. Do not copy a Windows virtual environment between machines.

```powershell
$env:PATH = "$PWD\.venv\Scripts;$env:PATH"
$env:OPENBLAS_NUM_THREADS = "1"
$env:PYTHONUTF8 = "1"
python -m pip check
python -m pip install --no-index --find-links ..\wheels --ignore-installed --dry-run -r docs\windows-lock.txt
python run_digital.py
python run_digital.py --resume
python -m tools.field_rehearsal
python -m tools.native_capture_check
python -m tools.check_waveform
python firmware\verify_serial.py
python -m digital.prepare --seconds 30
python -m digital.view
```

Preparation commands for a **fresh** environment follow. Only initialize a missing profile. The initial uv bootstrap used the existing Python 3.13 interpreter. `uv-cache`, `bootstrap`, `wheels`, the reference checkout and the local Markdown renderer stay outside Git.

```powershell
python -m pip install --target ..\bootstrap uv
..\bootstrap\bin\uv.exe venv --python 3.12 --seed .venv
..\bootstrap\bin\uv.exe pip install --python .venv\Scripts\python.exe -r requirements.txt -r requirements-digital.txt platformio pyserial ziglang==0.14.1
$env:PATH = "$PWD\.venv\Scripts;$env:PATH"
python -m pip download --only-binary=:all: -r docs\windows-lock.txt -d ..\wheels
python -m playwright install chromium --only-shell
python -m ziglang cc -O2 -shared -target x86_64-windows-gnu -o native/rspduo_ring.dll native/rspduo_ring.c
python -m ziglang cc -O0 -target x86_64-windows-gnu '-IC:\Program Files\SDRplay\API\inc' -o native/layout_check.exe native/layout_check.c
.\native\layout_check.exe
if (!(Test-Path field.local.json)) { python -m digital.prepare --init --seconds 30 }
Set-Location firmware\lilygo_tx
python -m platformio run -c digital.ini -e lora32_v21
```

For offline package repair with an existing 3.12 environment run `.venv\Scripts\python.exe -m pip install --no-index --find-links ..\wheels -r docs\windows-lock.txt`. Chrome also passed as a fallback via DF_CHROMIUM. No clean-machine offline driver or PlatformIO installation was tested.

## Preparation issues and outstanding checks

The restricted shell initially blocked GitHub and Zig cache access. Rerunning with the appropriate host permissions succeeded. Git's cross-account ownership check was handled per invocation and commits ran as the checkout owner. The first M0 run had 10 passes and two pytest fixture permission errors. Private per-run temporary directories and disabling the shared pytest cache fixed them. A shell encoding issue while editing the map was corrected with UTF-8. Git whitespace checking used cr-at-eol for Windows receipts preserved byte-for-byte by .gitattributes. No acceptance threshold was relaxed.

Four new regressions first failed on stale receiver state, resets with continuous labels, unequal spacing and altered recording indices. All passed after the fixes. A fifth exercised timed capture with synthetic station input. An intermediate 86-test run was superseded by the fresh 87-test run. The independent waveform fix and the driver download issue are described above. No serial commands reached a physical board.

**Tomorrow's decision** • Secure and verify paired IQ first. Confirm the actual radio profile, channel order, survey, gain and continuity. Use phase only until independent known positions support signed timing. If a valid packet still points to a reflection, retain all candidate regions and raw evidence. The software cannot establish site authorization or reliable 360° accuracy.
