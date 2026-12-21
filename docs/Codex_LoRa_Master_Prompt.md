# Codex implementation prompt | Two-station LoRa localization

You are the implementation engineer for my existing Comm Lab project. Treat this entire file as the task. Work in the actual DoA repository, write code, run tests and produce reproducible results. Start with the baseline and geometry campaign now. Continue through the feasible pre-hardware milestones in order. A plan alone is insufficient. Do not wait for radios before doing work that can be tested digitally.

## Operating rules

- Locate the folder containing `dfsys/`, `doa_app/`, `df_config.json` and `DF_SYSTEM.md`. If only `DoA_project.zip` exists, inspect and safely extract it to a fresh directory. Preserve the original ZIP, existing edits, measurements and calibration. Read applicable AGENTS.md instructions. Inspect Git status and record the starting revision or file manifest. Back up reviewed project changes and milestone logs to cementozz/AoA-TDoA-for-localization-using-2-stations- on main after each gate, including failure notes. Check remote history and verify each upload. Never force-push, flash boards, run bundled installers or transmit RF in this digital task.
- Use the existing Python application and web map. Support Windows for the laptop and Linux for station hosts. Keep the existing entry points and baseline algorithms usable. Avoid a wholesale rewrite, a second disconnected dashboard or a conflicting package named after an existing Python module.
- Keep private tokens, location data and large raw recordings out of reports, public fixtures and commits. Use sanitized simulation configs. Keep the original saved settings intact.
- Maintain `docs/IMPLEMENTATION_STATUS.md` with each milestone's commands, outputs, pass/fail status, assumptions, limitations and next executable step. At each checkpoint run relevant tests. Fix regressions you introduce. When blocked on an external dependency, record the exact blocker and continue independent work. Label evidence as analytic, measurement simulation, waveform simulation, recorded hardware or live hardware.
- If the full campaign exceeds the available runtime, finish a reproducible smaller campaign, record its actual sample counts and provide a resumable full command. Never invent performance results or imply simulated results were measured. Keep the stationary implementation ahead of optional tracking.

## Fixed system contract

Exactly two RSPduo stations, two omnidirectional antennas per station, one unknown LoRa target and a configurable list of surveyed reference packet beacons. Keep one beacon fully supported, compare two as the primary upgrade and test three for redundancy in simulation. No third antenna, extra station, RF switch or extra clock source. Start with equal-height 2D stationary localization. Search the full 360° jointly. Each individual pair still has front/back ambiguity. Support arbitrary surveyed station, beacon and calibration-target coordinates. Additional beacons are transmitters. The target still contributes only one independent inter-station TDoA per packet. Prefer asymmetric station placement with both pairs east–west and both broadside headings north. Do not hardcode a 45° layout, aligned beacon, physical antenna spacing or target side. Compare rotated pairs using unchanged hardware as an optional alternative.

Use metres east and north. Bearing and boresight heading are clockwise from north. For heading h, define the ordered baseline unit vector as (cos h, −sin h) in east/north coordinates, converting degrees to radians. Document actual A/B ordering, IQ sign and inversion once. At zero heading an eastward source must have positive model phase for the non-inverted convention. Test swapped channels. Use c = 299792458 m/s and signed TDoA = arrival at RX2 minus arrival at RX1. Reference angles to array midpoints. Reference timing to precisely specified antenna coordinates, initially channel A. Include midpoint-to-reference displacement in predicted timing. Use synthetic midpoint timing only in tests explicitly defined that way.

## M0 — Establish what already works

Inspect `dfsys/{config,station,dsp,central,sim,fusion,check}.py`, `dfsys/web/map.html`, `doa_app/sources/{aligner,rspduo_source}.py`, the native path if active, `firmware/lilygo_tx/src/main.cpp`, board definitions, launchers, docs, tests and measurement headers. In a clean environment record Python and dependency versions. Run `python -m pytest -q tests/test_dfsys.py` and `python -m pytest -q` from the project root. Preserve failures and skipped tests with reasons. Do not assume an earlier test count.

Check these findings against this checkout and adapt if the code has changed.

- Saved `df_config.json` has front-only arrays, 0.1724 m spacing and TDoA disabled. The test helper loads defaults via a missing config path and those defaults enable TDoA. Test both paths plus a separate new hybrid profile. Show effective settings in the GUI.
- The LilyGO B/T presets and simulated distributed link use FSK. The separate LoRa mode uses a repeating counter. Preserve FSK as a diagnostic baseline. A green FSK run does not validate LoRa. Existing RF profile values of 869.525 MHz target and 869.850 MHz beacon are simulation inputs only. Check active hardware configuration independently later.
- Review label jumps and dev_offset in station.py, clock and phase state on restarts, old pending pairs, stale fusion history, tracking before readiness and partial calibration writes in central.py. Review behind-ray acceptance and singular covariance in fusion.py. Distinguish source concerns from proven defects with failing regression tests first.
- Existing raw CSVs contain measurements, not four-channel IQ. Inspect available logs for useful diagnostics, identify unknown provenance and avoid using them as waveform-level evidence.

## M1 — First runnable result, geometry and ambiguity

Implement a seeded measurement-level simulator that can run headless without SDR drivers, GUI packages or a network. Add a CLI with smoke and full presets, seed, configuration, output path and resume. Provide tests and exact commands. The estimator may receive surveyed geometry and noisy observations only. Keep target truth and injected errors in a separate scorer. Assert that changing hidden truth never changes the estimator output.

For candidate p, midpoint s_i and ordered baseline vector d_i, predict phase as 2π f/c times dot(d_i, (p−s_i)/norm(p−s_i)). Compare calibrated phase via a wrapped angular residual. For timing antennas a_i predict range difference as norm(p−a_2)−norm(p−a_1). Exclude singular sensor points. Account for phase wrapping and extra branches if spacing permits them. Do not produce a trusted 90° bearing by blindly clipping an impossible noisy phase. For low-SNR cases retain the raw phase likelihood or flag model mismatch.

Compare the following on common targets, noise draws and spatial bounds.

1. Existing front-only weighted least squares, clearly labeled as a restricted baseline.
2. Both AoA branches and all distinct forward-ray intersections, with no timing. Reject negative ray parameters and handle nearly parallel or coincident rays explicitly.
3. Intersection ranking using signed TDoA, with angular and timing uncertainty. Keep alternatives and fallback cases.
4. Phase-domain spatial likelihood with optional TDoA. Begin with a uniform area prior and independent wrapped phase and Gaussian timing errors. Propagate shared calibration uncertainty or test sensitivity to correlations. Use a robust outlier option. Compare AoA-only and hybrid by disabling timing in the same solver.
5. If time permits, add the analytic special-case solution only as a check for suitable parallel arrays. Avoid dividing by near-zero direction differences or north offsets.

Use a coarse-to-fine area grid, preserve all plausible modes, weight cells by area and avoid counting overlapping refinements twice. Normalize stably, test grid convergence and check for mass clipped at boundaries. Compute a 95% highest-density region as a union of connected components. Distinguish total posterior mass of a defined candidate basin from mass inside its truncated contour. Show an unresolved status for ties or weak evidence. Never average disconnected locations into a midpoint or select the front branch by default. Mark weak geometry and residual conflicts. The nominal credible level must be checked on held-out trials.

### Mandatory regression fixtures

Use both headings zero, 16 cm spacing, equal heights, target frequency 869.525 MHz and ideal midpoint timing. RX1 is (0,0). Test the predictions at the exact coordinates independently of grid resolution. Use 0.01 ns tolerance for the rounded times below.

| RX2 | Candidate A | Candidate B | Expected TDoA A / B | Expected behavior |
|---|---|---|---|---|
| (20,0) | (10,20) | (10,−20) | 0 / 0 ns | Identical phase and timing. Equal modes under a symmetric prior and symmetric bounds. |
| (20,10) | (10,20) | (10/3,−20/3) | −27.414 / +53.759 ns | Identical phase. Signed timing can distinguish them. |
| (20,10) | (10,9) | (12,10.8) | −11.354 / −27.034 ns | Identical phase. A 20 ns timing sigma should leave substantial uncertainty for equal-prior point hypotheses. |

Also test source on a station, endfire, swapped stations, a target along the extended baseline, heading wrap, CFO sign, a missing station, timing far outside the physical interval, an excluded true position and a deliberately biased but precise timing measurement. A sign reversal must invert predicted TDoA. Use the geometric bound abs(true range difference) ≤ distance between timing references. For noisy measurements log the normalized excess and reject gross violations or downgrade, never silently clamp.

### Campaign design and deliverables

- Compare the archived geometry, symmetric controls, randomized asymmetric north-facing arrays and rotated controls at equal separations. Vary station separation 10–60 m, baseline azimuth, antenna spacing 8–17 cm plus the actual configured spacing, target distance 5–80 m from the midpoint, full azimuth, heading error 0–5°, phase noise 2–30°, timing noise 5–500 ns, signed biases and survey errors. Separate phase degrees from bearing degrees. Use feasible site limits when supplied.
- Sample 36 azimuth sectors with at least three range bands. Use a fast stratified screen before expensive dense-grid trials. Use at least 100 held-out trials per sector and range band for shortlisted configurations in the full reference scenario. Use independent seeds for selection and validation. Report actual counts, confidence intervals and the sampled parameter distribution. Avoid a brute-force Cartesian product.
- Test randomized beacon positions by modeling beacon measurement and survey errors. In the ideal calibrated case moving the beacon must leave target geometry unchanged. Do not claim to optimize beacon placement with an error-free reference model.
- Provisional success means a single accepted estimate within 10 m. Report successful attempts divided by all attempts, conditional errors, missed fixes and unresolved fractions separately. For a proposed coverage rule, label a sector usable in a range band when ≥90% of its attempts succeed. Report the usable sector fraction per band, the worst sector and uncertainty. Report wrong confident fixes at a declared confidence threshold and distance tolerance. Count ambiguity resolution only where distinct hypotheses exist. Also report bias, RMSE, median, p95, nominal vs empirical region coverage, area, and how often TDoA worsens error. Never tune thresholds on the held-out set.
- Save `results/geometry/` with a run manifest, machine-readable results, full-azimuth maps, errors versus timing uncertainty, ambiguity and rejection rates, uncertainty calibration and ranked candidate layouts. Summarize which sectors fail, the timing threshold vs geometry, whether parallel north-facing stations suffice and which two layouts to test first. Report if none meet the proposed targets. This milestone must run before choosing the physical layout.

### Beacon count experiment, required in M1 and repeated after M4

Use the same station layouts, target packets and common channel and clock disturbances for one, two and three beacons. Start with a fixed total reference airtime budget and identical target cadence. Report any increased-airtime experiment separately. Include reference packet loss, burst obstruction, one biased link, common drift, independent survey errors, frequency-dependent offsets and a misleading high-SNR reflection. Model update age and use a realistic beacon schedule. Never give the estimator the injected biases or the simulated truth.

- Compare each single reference against the combined set. Test two references with complementary paths to both stations and a weak configuration with similar bearings. In perfect calibration, extra references must leave the target likelihood unchanged. The symmetric mirror fixture must remain ambiguous for every count.
- Report matched reference rate, age, held-out phase and timing bias/RMSE, time to recover from loss, sector coverage, p95 position error, false confident fixes, unresolved rate, airtime and setup effort. Include paired uncertainty intervals across independent runs. Save a per-count comparison and recommended placement in `results/geometry/beacon_comparison.csv` and the summary.
- Recommend the smallest count meeting the coverage and reliability goals. Justify a second beacon by repeatable improvement on held-out data or recovery from a demonstrated outage. Test a third as a consistency check when two disagree. Do not recommend more hardware on training results alone. If no option passes, report the remaining failure modes.

## M2 — Protect scarce lab time with capture and replay

Use a common dual-channel source interface for simulated, recorded and real streams. Preserve raw device indices, counter width and wrap handling, a monotonic sample index per epoch, sample rate, filter delay and decimation mapping. Separate true loss, verified wrap and uncertain label jumps. On unresolved discontinuities start a new epoch and flush affected buffers, associations, clock model, channel corrections and estimates. Reproduce ±1,032,192 counter jumps, sample gaps, delayed packets and reboots. Ensure a stale payload cannot restore a previous session.

Record both channels locally at each station with short continuous and triggered pre/post windows, periodic windows independent of detection, and an explicit overflow counter. Save format, scaling, channel order, serial, frequency, gain, geometry version, sample start, timebase, epoch, trigger, gap list and calibration ID. Keep evaluation truth in a sidecar. Implement checks for truncation, missing chunks, storage exhaustion and integrity. Replay through normal station and central code using a deterministic clock. Demonstrate identical packet IDs, sample indices and numerically equivalent estimates across different chunk sizes and replay rates. Test a corrupted and a truncated recording. Avoid blocking acquisition on network or disk writes.

## M3 — One complete LoRa path

Implement one interoperable stationary profile first, SF7, 125 kHz, with explicit coding rate, preamble, sync word, header, IQ direction, whitening, interleaving, FEC and CRC matched to the selected firmware. Keep old commands compatible. Add separate, clearly named LoRa beacon and target profiles and status readback. Give each physical beacon a unique stable ID, survey coordinates, frequency, enabled flag and schedule. Keep old single-beacon files readable. Reject duplicate IDs. Pair the same transmission across receivers by decoded ID, boot ID and sequence, including when different beacons reuse a sequence number. Preserve these IDs in recordings and exports. Define a versioned packet containing transmitter role/ID, boot ID, monotonic sequence and a payload that varies across packets. Document byte order, wrap, reset and one test vector. Build for the applicable PlatformIO board when available, with no flashing.

### Localization packet v1

Use raw LoRa with an explicit PHY header and payload CRC enabled. Start with SF7, 125 kHz bandwidth, coding rate 4/5 and eight programmed preamble symbols. Preserve standard synchronization chirps. Replace the repeating text message in the new profile with a **16-byte binary application payload**. Keep the existing FSK diagnostic profile separate.

| Byte offset | Field | Meaning |
|---|---|---|
| 0 | Version, uint8 | 1 |
| 1 | Role, uint8 | 1 for reference, 2 for target |
| 2–3 | Transmitter ID, uint16 | Unique per device, e.g. B1 = 1, B2 = 2, target = 101 |
| 4–7 | Run ID, uint32 | Shared trial number that changes between experiments |
| 8–11 | Boot ID, uint32 | New value on transmitter restart or before sequence wrap |
| 12–15 | Sequence, uint32 | Increment for every RF emission, including retries |

Use unsigned big-endian fields. Target 101, run 42, boot 0x12345678, sequence 125 gives this payload before the radio adds its header and CRC.

```text
01 02 00 65 00 00 00 2A 12 34 56 78 00 00 00 7D
```

Both stations must decode the same version, role, transmitter, run, boot and sequence before forming a pair. Keep one observation per receiver per emission. A missing packet stays missing. Timestamp the same waveform landmark from each receiver’s sample counter. Never use transmit-loop time, decoder completion or the laptop arrival time for TDoA.

Implement explicit serialization in the LilyGO firmware and Python with a byte-for-byte cross-language test using the vector above. Transmit a byte buffer with an explicit length so embedded zero bytes survive. Reject unknown versions, unregistered ID/role combinations, incorrect run, wrong length, invalid CRC and duplicate observations. Keep the target’s role fixed when it is used for calibration. Record calibration stage and surveyed point separately. Test delayed packets after reboot and wrap. Keep receiver epoch validation separate from the common transmit identity.

Generate real CSS IQ including sync and payload. Test dechirp/FFT preamble acquisition, up/down chirps, CFO, sampling-rate error, fractional timing, demodulation, decoding and CRC rejection. Use an independently generated known-good vector or capture before claiming interoperability. A self-roundtrip alone must be labeled provisional. Keep FSK and ideal measurement tests separately identified.

Use independent station clocks, continuous fractional propagation delays, shared within-station timing, interchannel phase drift and gain imbalance, noise, reflections with physically linked delay and direction, fading, clipping, dropped blocks and packet loss. Define where SNR is measured. Check actual filter passband versus CFO and occupied bandwidth. Separate acquisition range from tracking range. For the archived 2 MS/s and decimation by eight, 250 kS/s gives 256 samples per SF7 symbol. Do not confuse sampling interval, interpolation precision and achievable delay accuracy.

## M4 — Pairing, timing and calibration

Pair only CRC-valid packets of identical role, transmitter, boot ID and sequence under compatible receiver epochs and configurations. Handle duplicate, reordered, missing and replayed packets with bounded queues. Station session IDs are distinct. Never use packet receipt time on Wi-Fi as propagation time. Test zero false associations in deterministic fault cases. In the LoRa path, missing identity must prevent a claimed matched hybrid fix.

- Audit the existing beacon list, channel indexing, overlap checks, _solve_heading, first-beacon frequency reference, target calibration using the first beacon position and pooled CFO history. Make results invariant to beacon list ordering. Never infer the target calibration position from the first reference. Use an explicit common reference frequency and verified cross-frequency corrections. Keep acquisition and residual diagnostics per beacon and channel.
- Support staggered same-channel reference slots with guards and collision rejection in simulation. Decode IDs from a shared stream rather than creating duplicate channelizers. The current validator rejects overlapping frequencies. Permit intentional sharing only in an explicit scheduled profile. Test slot drift and missed scheduling. For separate frequencies validate passbands and phase and delay transfer before combining. Beacon transmit clocks do not have to agree for same-packet RX2 minus RX1 timing. Slot coordination is a separate implementation requirement.
- Track differential phase independently at each station. Subtract each beacon’s own predicted geometric phase before circular combination. Survey heading externally by default. Optionally estimate a small heading correction only when calibrated phase observations constrain it. For a common phase bias and model kd sin(azimuth − heading), check the rank and conditioning of rows [1, −kd cos(azimuth − heading)] with angles in radians. Equal and opposite bearings can have equal derivatives. Reject ill-conditioned or multi-solution fits, reprocess past residuals consistently after heading changes and freeze the surveyed heading when information is insufficient. Use circular statistics and freshness checks. Calibrate residual phase and timing at the target frequency using the actual surveyed calibration-target coordinates. Apply both stations' corrections atomically. Keep a different position for validation.
- For each matched beacon, subtract its predicted geometric propagation difference from measured RX2 minus RX1 arrival. Estimate relative clock offset and drift, propagate uncertainty to target time, compensate relative sample rate, and avoid counting the same drift correction twice. Compare robust linear fitting with the existing method. Use bracketing interpolation when available and report its latency. Do not infer sample drift directly from CFO without evidence.
- Compare the existing fine-delay method, normalized correlation and a LoRa-aware matched estimator on exactly the same packets. Record sign, bias, spread, outliers, runtime and sensitivity to multiple peaks. Benchmark same-frequency time slots separately from the existing two-frequency scheme if feasible. Do not send same-frequency signals through a channelizer that assumes distinct frequencies.
- Fit one relative receiver clock model from matched, geometry-corrected beacon pairs at their own acquisition times. Track per-beacon residual bias and quality. Do not fit an unconstrained common offset plus independent free offsets without a reference constraint. Account for shared clock errors and do not treat repeated observations of a biased path as independent evidence. Single-station receptions may support local phase only. Never subtract a B1 reception at RX1 from a B2 reception at RX2.
- Compare references against time-aligned predictions. If two conflict, use independent evidence to isolate a fault or inflate uncertainty and suppress the affected fix. Avoid trusting the stronger signal by default. With three, test one-outlier rejection and common-mode failure. Fall back to one fresh validated reference after dropout, age out stale calibration, and require consistent reacquisition before readmitting a recovered source. Test all-beacon loss, ID collisions, configuration reordering and restart.
- Use independent validation residuals, prediction age, calibration uncertainty and correlation quality in timing weights. Do not reduce persistent bias by averaging. Reject stale or inconsistent timing and show AoA-only alternatives. Expired phase calibration disables its bearing. A new session, unexplained gap, incompatible settings or failed calibration must never leave a stale live fix. Keep acquisition and diagnostics available throughout.
- Fuse only compatible measurements from the same target transmission. Smooth stationary estimates only afterward. Log evidence for each rejection, fallback and calibration transition.

### Multipath evaluation and mitigation

Packet identity prevents many association errors. Every reflected copy of an emission carries that identity too. Keep payload validity separate from the reliability of timing and angle.

1. Record individual A/B IQ and a receiver observation with the decoded key, station, epoch, absolute sample index, fractional offset, reference landmark, CFO, SNR, differential phase and circular spread, coherence, timing uncertainty, peak quality and rejection reason. Map multiple peaks from one emission to hypotheses in one observation. Preserve the original samples. Lock arrival to the start of the first downchirp after sync symbols for this profile, accounting for filter delay and sample-rate conversion. Test sign and alignment with injected delays.
2. Compare preamble-only timing to a correctly remodulated, CRC-verified full-packet template after CFO and sampling compensation. Check the full template against an independent waveform first. Compare plausible early arrivals with the strongest peak only where distinguishable. Unresolved reflections can bias a single peak. Do not automatically choose the first or strongest one. Track peak width relative to a clean template, secondary peaks outside the main lobe, fit residuals and consistency across chirps. Compute robust interchannel phase over aligned windows. High coherence can still describe a stable reflection.
3. Test a clean direct path, one weak echo, a stronger late echo, a blocked direct path, a reflection affecting only one reference, and a stable target-only reflection. Include excess delays of 10, 50, 100, 300 and 1000 ns and a separate resolvable long-delay control. Vary direction, amplitude and phase coherently across each pair. Fit quality thresholds on training cases only. Inflate uncertainty or exclude unreliable time and phase independently. Preserve multiple regions or no fix when evidence is weak. Extra reference beacons do not calibrate away a reflection unique to the target.
4. Report a paired comparison of legacy association versus decoded IDs, then identical new packets with and without multipath screening. Separate wrong pair rate from timing bias, phase error, p95 position error, false confident fixes and rejected fraction over all attempts. Compare longer preambles only at documented airtime cost. Do not claim improvement if the worst cases merely disappear from the accepted subset.

## M5 — Integrate and rehearse

Extend the existing central web map and offline view. Support geometry planning, calibration, simulation, replay, live mode and a compact diagnostics view. Render both angular branches, signed TDoA band, all plausible candidate regions, 95% contours, region areas, timestamp, epoch, uncertainty, status and fallback reasons. Display every beacon’s ID, position, last matched age, phase and timing residuals, health, weight and reason for exclusion. Show active reference count and disagreement warnings. Expose effective firmware profile, clock residuals, SNR, phase, CFO, sample gaps and pairing counts. Separate a truth overlay from estimation. Export packet measurements and per-fix results with units and reasons. Exercise the API and browser behavior for a tie, valid fix, beacon loss, timing degradation, receiver restart and recovery.

Run the full test suite, a short waveform-level end-to-end test and a sustained virtual two-station rehearsal. Measure latency, throughput, memory, queue growth and gaps on the actual development host. Report the host. Do not extrapolate its throughput to a Pi as a measured result. Verify the original simulation remains available. Test commands from a clean working directory or documented project root.

## M6 — Hand off a lab-ready package

Provide exact tested installation and launch commands for each mode, a Windows laptop guide and Raspberry Pi station guide, configuration examples without secrets, firmware build and status instructions, experiment manifest, storage calculator, scripted self-checks, an equipment checklist and a four-hour lab card. The physical plan must record and replay a short capture first, validate beacon phase and timing independently, calibrate at a surveyed target point, validate at a different point and test both sides of the baseline. Include B1 alone, B2 alone, both interleaved and a deliberate dropout if two units are available. A third physical beacon is optional. Preserve all failures and raw recordings. Do not assume authorization to transmit or assume the saved frequency plan is valid at the site.

At completion, return the changed files, precise run commands, automated results, quantitative geometry findings, unresolved risks and the first three actions at the lab. Separate implemented, tested, blocked and hardware-only items. Do not call the system accurate or nearly 360° until measured evidence supports that claim. Defer particle tracking and advanced estimator variants until the stationary path passes.

## Resuming work in another Codex session

Read this file and `docs/IMPLEMENTATION_STATUS.md`. Check the current diff, verify the most recent passing command, then continue from the first unfinished milestone. Preserve evidence, existing files and the same hardware constraints. If only M0 and M1 were requested for this run, stop after delivering their runnable simulations, tests and actual results. Otherwise continue all feasible digital work.
