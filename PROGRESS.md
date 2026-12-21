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
