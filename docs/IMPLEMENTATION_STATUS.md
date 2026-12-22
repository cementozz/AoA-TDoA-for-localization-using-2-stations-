# Comm lab | Digital verification log

## 21 December 2026 · M0 baseline

- Inspected the supplied ZIP, distributed path, hardware stream code, station launchers, firmware and tests. Archive checksum is in docs/base.sha256. No original Git history was present.
- Linux, Python 3.12. Installed pytest, lora-phy and PlatformIO. The original python -m pytest -q tests/test_dfsys.py passed 11 tests. The original python -m pytest -q passed 55. An unrelated pytest plugin issued a deprecation warning.
- The existing distributed presets and simulation use FSK. The local saved profile uses front-only arrays and disables TDoA. Defaults used by original tests enabled timing. Actual RF performance remains unknown.
- Added run_digital.py, a sequential test runner that stops at the first failing gate. Receipts include code/dependency fingerprint and evidence hashes. Use --resume after an interruption. Changing source invalidates prior receipts.
- Removed embedded serials and credentials from the published launchers. Private settings, raw measurement archives, calibration, stale bundles and installers stay outside the public backup. Preserve your local originals. Windows launchers now request local settings.
- Initial unpinned PlatformIO dependency extraction ran out of space on the home volume. Retrying using a project-local build cache and a pinned ESP32 platform.

## M1 · Geometry and reference experiments

- Five tests passed including three signed timing fixtures, a mirror tie, channel order and physical consistency. Reproduce with python run_digital.py --until 1. See results/full/m1 for design, screen, independent validation, legacy subset, timing sensitivity, reference calibration and sector maps.
- Screened 29 layouts then tested two finalists on the same 10,800 new positions each, 100 per 10° sector per range band. At 10° phase sigma and 20 ns timing sigma, 52.63% (parallel) and 52.40% (rotated) of all attempts produced an accepted fix within 10 m. Phase-only achieved 15.27% and 22.38%. The 90% target is unmet. Rejected and ambiguous trials remain in the denominator.
- The 3 m evaluation mesh and finite 96 m prior affect results. The nominal 95% regions covered about 92% using nearest-cell truth. These are measurement-level simulations. The fixed-slot reference stress test reports clock and phase errors independently of this sweep. No physical deployment is proven.

## M2 · Capture and restart handling

- New digital/record.py records aligned A/B complex64 samples asynchronously in private directories with per-block SHA-256, counter, epoch, metadata and a completion marker. Complex64 uses 32 MB/s per two-channel station at 2 MS/s. Buffered trigger and periodic windows are available as a Python API. The station option --record recordings uses continuous mode.
- A negative test reproduced an old position surviving receiver restart. Fixed by retiring the session, clearing pending pairs, calibration, timing and active estimates. Device jumps reopen the session. Target corrections now commit together. Tracking is blocked on incomplete calibration.
- python -m pytest -q digital/tests/test_m2.py tests/test_dfsys.py passed 15 tests. Simulated wrap, counter jumps in both directions, missing, corrupt and truncated blocks, reserve exhaustion, different replay chunks and old sessions. Native hardware callback behavior remains unverified.
- Public backup uses an explicit source allowlist and synthetic demo defaults. The first bulk upload was rejected during privacy review. No local settings or measurement data are necessary to reproduce the digital program.

## M3 · Packet format, firmware and waveform

- Added a 16-byte network-order v1 serializer to the LilyGO firmware and a mirrored Python parser. V commands select device role, transmitter and run. Old B/T commands remain FSK. Terminal V profiles stop on reboot. No RF or flashing performed.
- Python uses lora-phy 0.3.0 for coding with a correction to public sync chirps and excess encoder padding. The receiver uses a separate dechirp and FFT implementation, CRC validation, delay, phase, CFO and sample-rate fits. The target timing reference is the first downchirp after sync.
- Three tests passed with python -m pytest -q digital/tests/test_m3.py. A native C++ test matched the Python packet bytes. The four synthetic clean cases span −3800 to +4000 Hz and −5 to +5 ppm, at 32 dB SNR. Corrupted payload and noise-only windows were rejected. Self-generated CSS is provisional until an independent modulator or RF capture confirms interoperability.
- The project-local PlatformIO cache, espressif32 6.10.0 and RadioLib 7.8.1 resolved the build issue for lora32_v21. Other boards still need verification.

## M4 · Identity, calibration and reflected paths

- Added digital/engine.py and digital/trial.py for one shared-frequency stream. Match CRC-verified keys, retain station-specific epochs, bound pending pairs, fit relative sample-clock drift, correct per-beacon geometric delay and circular phase and withhold a position when the references disagree or expire. Heading is surveyed. Target calibration uses an explicit separate point and requires five stable pairs.
- Five tests passed in the public tree with python -m pytest -q digital/tests/test_m4.py. A 14-emission IQ trial produced three waiting states and four synthetic fixes near (10,20) m. Replay with different chunks repeated the estimates. Other tests cover duplicate, reordered, missing and rebooted identities, epoch changes, timing fallback, conflict and third-reference outlier rejection.
- results/full/m4/multipath.csv compares raw correlation, the original fine-delay method, sync-only and full template estimates. All three strong 18 µs late echoes were rejected. All three blocked-path cases passed signal quality with 305–306 ns bias. Short echoes can pass too. CRC and the 16-byte packet fix identity, but a reflected copy retains that identity. Treat the map as conditional on a direct path.
- The first clean checkout exposed an assumption that df_config.json exists. Fixed the fingerprint to support a missing private config. The sanitized default enables timing, while the supplied local config disabled it.

## M5 · Map and rehearsal

- Added digital/stream.py, digital/view.py, dfsys/web/lora.html and opt-in integration in dfsys/station.py and dfsys/central.py. A single channelizer handles the LoRa profile. Live receiver reports carry the server configuration version. A bounded sender keeps network waits off the acquisition loop. The FSK path remains separate.
- The standalone results/full/m5/map.html shows signed delay, angle branches, candidate masses, the nominal region and a separate truth toggle. The offline loss and restart pages are illustrative. The live API was exercised with synthetic station messages. Packet windows are a separate test from full-rate recording.
- The installed Chromium launcher had no browser binary. The Playwright CDN returned 403. Using local headless Chromium 158 via DF_CHROMIUM resolved this. The browser test verified a two-region tie, timing fallback, waiting and recovery, a hybrid fix, stale timeout and station restart.
- A dual-channel 2 MS/s synthetic packet passed channelization, detection and decoding with identical reports under two replay block sizes. A 60-second virtual run delivered 60 of 60 target pairs, with one pending observation at most. See benchmark.json for host and timing. This benchmark times scheduled windows on Linux x86-64. It cannot establish Pi throughput or test real network latency.

## M6 · Reproducible handoff

- Ran the complete public source tree with Python 3.12, g++, Chromium 158 and the dependencies in results/full/m0/profiles.json. The command was python run_digital.py with DF_CHROMIUM pointing at the working executable. M0–M6 passed in order. The M6 regression ran 78 tests, all passed with one unrelated pytest plugin deprecation warning. Re-running python run_digital.py --resume verified all seven checkpoints. The runner writes results/full/RUN.md after each stage, including failures. Missing, malformed or altered evidence invalidates the checkpoint.
- Added digital/prepare.py and run_digital.bat. The field example starts with timing disabled and requires a surveyed target calibration. Reset now requires a fresh calibration when one was configured. Replay can finish calibration at an explicit recorded sequence. See docs/START.md for laptop, Raspberry Pi, build, profiles, disk budgeting, first capture and replay.
- Included native source and build scripts. sh native/build_linux.sh succeeded on x86-64. The older firmware could resume transmission at power-up. Changed startup to OFF, pinned RadioLib 7.8.1 and rebuilt lora32_v21 successfully in the public tree. The build used 22,776 bytes of RAM and 351,057 bytes of flash. No firmware was flashed or transmitted.
- The 60-second window rehearsal used 240 observations, 5.79 seconds of host time, p95 processing time of 23.8 ms per observation and zero missing target pairs. Real RF, Windows and Pi rates remain unverified. See docs/FINDINGS.md for the coverage shortfall, references and outstanding work.

### Backup history

| Stage | GitHub main checkpoint |
|---|---|
| M0 and M1 | [67bde48](https://github.com/cementozz/AoA-TDoA-for-localization-using-2-stations-/commit/67bde48e23ab1d58e7b1d835dec9991dc55f87ba) |
| M2 | [58d4d0f](https://github.com/cementozz/AoA-TDoA-for-localization-using-2-stations-/commit/58d4d0f9a6a16672adf082ebfc79d4a8231c9e70) |
| M3 | [0d89431](https://github.com/cementozz/AoA-TDoA-for-localization-using-2-stations-/commit/0d894315506cfe61f10b9209271f87a32af08d48) |
| M4 | [bd7b38d](https://github.com/cementozz/AoA-TDoA-for-localization-using-2-stations-/commit/bd7b38dc9a29a2c780c5702c681a8b8e3dd751f8) |
| M5 | [326fc1b](https://github.com/cementozz/AoA-TDoA-for-localization-using-2-stations-/commit/326fc1bc61641aac8b932e52940d3949c718c21e) |
| M6 and later | [History of this log](https://github.com/cementozz/AoA-TDoA-for-localization-using-2-stations-/commits/main/PROGRESS.md) |

### Next checkpoint

Start by verifying the current tree with python run_digital.py --resume. The highest priority is an independently generated LoRa waveform or short paired board capture. Preserve all failures privately. Before increasing the coverage claim, test the north-facing candidate on both sides of the baseline with independent validation positions and measure bias, lost pairs and false fixes. Update this log and the linked evidence at every change, including failed experiments.

### Clean-checkout recovery test

The [M6 release](https://github.com/cementozz/AoA-TDoA-for-localization-using-2-stations-/commit/df14a07fea8165fb484c696df15c23467352427d) contains 137 versioned files. A fresh export of its tree verified all seven saved receipts. The profile initializer produced a local example, the offline map opened from its generated file in browser testing, and the station CLI loaded. In a separate disposable checkout, an intentionally failing baseline assertion stopped the smoke run at M0 with 1 failed and 12 passed. No M1 receipt was produced. Restoring the unmodified test and running python run_digital.py --preset smoke --until 1 --resume passed M0 and M1. The injected test was never included in the repository.

## 21 December 2026 · System report and follow-up study

- Added [the nine-page LaTeX report](docs/report/LoRa_Localization.tex) with eight vector figures. Compile twice using pdfLaTeX. Checked the nine rendered pages, links, numbers and all seven saved gate receipts. No changes to station software.
- Ran python -m docs.report.burst_study from the root. [Five cases](docs/report/burst_study.csv) each used 1,296 positions with a 1 m grid. With 75% shared simulated variance, accounting for correlation cut errors beyond 10 m from 130 to 66 while withholding 80 additional fixes. The true shared fraction is unknown in the field. Next estimate it on separate training sessions.

## 22 December 2026 · Preflight and original bug audit

- Verified upstream revision 6e03b27, restored missing lora-phy and test dependencies on the fresh Linux host, checked saved receipts, then reran the original full suite in a clean export. All 78 tests passed. Rebuilt native Linux library and lora32_v21 firmware from clean build outputs. No radios were connected or flashed.
- Reproduced a phase-only calibration failure with stable phases and alternating ±50 ns delay residuals. Allowed target calibration to proceed in phase-only mode despite finite timing scatter. Hybrid operation still requires delay spread at most 35 ns. Both modes retain the phase and reference quality checks. The live CLI now requires an explicit timing boolean and calibration point, and the live Finish action rejects stale data. Added the pair count and timing fallback explanation to the LoRa map.
- Three new regression checks passed. Ran python run_digital.py without resume after the fixes. All seven gates passed with 81 final tests and one third-party pytest deprecation warning. See [receipts](results/full/RUN.md).
- Added python -m tools.field_rehearsal and ran three synthetic cases. Each decoded 24 packets per station at 2 MS/s, matched 12 target pairs, committed six calibration pairs and checked three validation pairs. Replay matched the live software path. One and two references with timing recovered the test position. With timing off the two-reference case retained ambiguity. See [case results](results/full/field_rehearsal.jsonl).
- [12-item audit and first-session checklist](docs/FIELD_CHECK.md). Live LoRa decoding with the actual board, physical sampling and survey errors, multipath and empirical confidence remain unverified. The older FSK presets are not the v1 workflow.

## 22 December 2026 • Windows field preparation from 6147f80

A fresh main clone matched the requested revision and passed git fsck. See [field card](TOMORROW_START_HERE.md), [gate receipts](results/full/RUN.md) and [rehearsal cases](results/full/field_rehearsal.jsonl). This checkpoint contains synthetic data only. No hardware was connected, flashed or used to transmit.

| Gate | Fresh Windows evidence and actions |
|---|---|
| M0 | 12 passed. Missing private FSK config selects defaults. V1 field template requires calibration and starts timing off. A first run stopped on pytest temporary-folder permissions. A separate temporary folder and disabled shared pytest cache resolved it. |
| M1 | 5 passed. Seed 416, 10,800 held-out targets per finalist. Parallel hybrid 52.63% within 10 m, phase 15.27%. Sector goal still missed. Separate measured spacings now validate. |
| M2 | 4 gate tests passed. Additional regressions reproduced missed reset with continuous indices, altered block indices and stale receiver state. See digital/tests/test_field_windows.py. Added epoch checks, timer, capture-only mode and per-epoch session metadata. Native callback disk test passed 60 million samples per channel, two stations, zero gaps. |
| M3 | 4 passed using Zig C++ and the published vector. Independent zero-pad waveform initially decoded but failed quality at residual 0.391. Corrected unused final codewords after CRC, retained coded CRC and quality thresholds, enforced header checks. See tools/check_waveform.py. Verified V, s and o with firmware/verify_serial.py. PlatformIO build succeeded. |
| M4 | 8 passed. New target calibration collection restarts after a long gap or boot change. Invalid replay calibration boundaries fail explicitly. Blocked-path bias still reached 306 ns. |
| M5 | 3 passed. Exposed online state, gaps, count, phase, quality and CFO. Missing heartbeats reset stale calibration. Checked map screenshots, mirror tie, stale target, timeout and restart. 60/60 scheduled targets matched in 60 virtual seconds. |
| M6 | The first complete regression passed 86. Added timed capture coverage. Final python run_digital.py passed 87 with no skips. python run_digital.py --resume verified seven receipts. python -m tools.field_rehearsal passed all three cases with exact agreement at 15643 and 65536 samples per chunk. |

Added launchers 00–12 and tools/field.py. Preserve private recordings and snapshots. Verify the USB bridge, physical board, simultaneous tuner rates, over-air packet compatibility and timing on known points next. Separate PCs and Pi stations need their own setup. Driver download for CP210x returned HTTP 403. No physical RF performance claimed.

### Windows handoff verification

Pushed 94e508a and verified matching local, fetched and remote main hashes. The 06/07 launcher routes ingested synthetic samples using normal HTTP and created two replayable sessions. Verified 08 constructs separate commands and requires different serials. Tested 09/10 with synthetic matching target keys and no references. The map withheld the fix. Forced a loopback connection refusal and verified the bounded sender recovered on the same server and key. Actual Windows consoles, LAN and Pi radio service still need physical checks. Added the [readiness report](HARDWARE_READINESS_REPORT.md) and reviewed Windows dependency lock. Local HTML copies and driver caches stay out of version control.
