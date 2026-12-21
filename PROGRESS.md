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
