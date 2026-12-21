# Two-station LoRa localization | Final field plan

**Decision to make before the lab**  
Can two north-facing antenna pairs, placed at different east and north coordinates, distinguish competing transmitter locations often enough to be useful? The first digital run must show **where** it works, **how accurate timing must be**, and **where the map should keep more than one region**.

**First lab priority**  
Get a short, synchronized pair of four-channel recordings with sample counters and surveyed positions. Replay it on the laptop before spending time on the live map. If the session ends early, those recordings still support useful work.

## 1. Fixed design and open decisions

| Fixed | Chosen from evidence |
|---|---|
| Two RSPduos, two monopoles on each, one LoRa target and at least one surveyed packet beacon | Beacon count, coordinates, antenna spacing and timing update interval |
| Stationary, equal-height 2D test first. Both arrays initially run east–west, broadside north | Whether a different orientation earns enough extra coverage to justify changing the fixture |
| No third receiving antenna, extra receiving station or RF switch | How much weight to give TDoA at each measured quality level |
| Search all azimuths and keep plausible alternatives | Actual usable coverage, range and accuracy |
| One central laptop. Support current station hosts and offline replay | Which timing estimator and clock model survive held-out tests |

Use local metres with east as x and north as y. Angles are clockwise from true north. Survey both array midpoints, the antenna used for timing at each station, cable order, spacing, height, heading and every beacon position. One beacon cannot separate an unknown heading from an unknown differential phase offset.

The earlier 45° layout is one comparison case. There is no required baseline inclination or beacon alignment. Randomize layouts in simulation, then physically install a surveyed layout selected for the actual site. An asymmetric layout removes a common mirror symmetry, but can still have poorly observed directions.

### How many beacons should we take?

**Bring two if available.** Start with B1 alone, then compare B2 alone and both together. Simulate three before allocating lab time to a third unit. One remains a supported configuration.

| Setup | What it lets us check | When to use it |
|---|---|---|
| B1 only | Minimum setup with surveyed headings | Use if timing, phase and coverage remain stable through the test |
| B1 + B2 | Independent propagation paths, a cross-check on calibration and continuity during blockage | Keep if the improvement repeats on held-out positions or one reference regularly drops out |
| B1 + B2 + B3 | Whether a third reference helps isolate a biased path when two disagree | Add only if the two-reference tests show a real problem and the third improves it |

Both receivers must hear the **same beacon packet** for a clock comparison. Each known transmitter provides a calibration observation. The unknown target still produces one range difference between two receivers. Even perfectly calibrated extra beacons cannot separate the two locations in the symmetric mirror test below.

**Placement.** Give B1 and B2 clear paths to both stations. Aim for different bearings and different potential obstructions at each receiver. Avoid placing both behind the same obstacle. If checking heading, avoid symmetric bearings such as +30° and −30° relative to broadside. The phase model has equal local heading sensitivity at those two angles. Keep the mechanical heading survey as the default.

**Transmission and comparison.** Give each beacon a unique ID and survey record. Stagger transmissions with a guard interval on a shared channel only after the receiver supports that mode. Otherwise verify separate channels and calibrate their relative delays. Log which packet both stations received. Compare configurations at equal total reference airtime and target cadence. Hold back separate target positions for evaluation.

**When references disagree.** Compare residuals at the same time after subtracting each beacon’s known propagation and phase. Two conflicting references alone cannot identify the bad one. Use an independent check or flag the disagreement and widen uncertainty. If one drops out, use the remaining validated reference while fresh. If neither is trustworthy, suppress affected estimates and keep recording.

## 2. What the archive changes about our plan

| Verified in the uploaded source | Consequence |
|---|---|
| The distributed LilyGO presets B and T select FSK. The separate LoRa mode sends a short repeating counter. The simulator generates FSK. | Keep FSK for diagnostic comparison. Add explicit LoRa beacon and target profiles with packet identity, matched decoding and CRC. Read back the active profile at setup. |
| The saved configuration has TDoA off and both stations front-only. The test helper loads code defaults with TDoA on. | Exercise both profiles. Use a new full-azimuth simulation profile and require validated timing for hybrid operation. Preserve the surveyed configuration. |
| The saved spacing is 17.24 cm. Some older test CSV headers report 16.5 cm. | Measure the fixture. Compare the physical value to 16 cm in simulation. Do not silently substitute a nominal spacing. |
| The raw CSVs contain packet summaries including phase, coherence and device index. | Use them for diagnostics. Save actual dual-channel IQ for waveform replay. |
| Station code handles reported counter jumps by changing the relationship between the device and processing counters. | Test each discontinuity and invalidate timing across uncertain intervals. Hardware must establish which jumps mean data loss. |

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

### Reflection check during the field test

Record a clean line-of-sight point, then repeat with the same radio settings and surveyed endpoints near a reflector or with a temporarily obstructed path. Keep the raw A/B signals at each receiver. Log the decoded ID, sample index of the first downchirp after sync, fractional timing, CFO, coherence, phase spread and correlation peak quality. Repeat for a single obstructed beacon and separately for the target.

A CRC-valid packet can still arrive over a reflection. Compare the same IQ with and without multipath checks. Report timing bias, angular error, missed fixes and confidently wrong positions. If paths merge, mark uncertainty and keep alternative regions visible. A second reference can help check calibration, but it cannot reconstruct a blocked target path.

## 3. Build sequence and evidence

| Order | Work | Evidence required before relying on it |
|---|---|---|
| 0 | Preserve the current system and run tests using both actual and default settings | Reproducible baseline, environment details, test failures and configuration differences |
| 1 | Compare feasible placements and phase-domain fusion over 360° | Seeded maps, per-sector errors, ambiguous areas and a timing requirement for each shortlisted geometry |
| 2 | Add IQ capture, replay and sample continuity checks early | An interrupted recording is detected. Replaying the same data produces the same packet observations. No fix crosses a restart. |
| 3 | Implement LoRa profiles, waveform simulation, synchronization and decoding | Independently verified packet vectors, correct identity and CRC, fractional delay tests, logged loss and false matches |
| 4 | Calibrate phase, clock offset, drift and target-frequency residuals | Errors on different packets and positions from those used to calibrate. Expired timing disables hybrid fixes. |
| 5 | Integrate the map with the same station and central code for simulation, replay and live operation | Demonstrate a unique region, mirror regions, weak timing, loss of reference, and recovery. Confirm that toggling the truth overlay cannot change an estimate. |
| 6 | Rehearse a full run without radios | One documented launch sequence, passing smoke tests, timed replay, storage estimate, data export and recovery procedure |
| 7 | Collect hardware evidence, then replay and compare algorithms | Original recordings with metadata, an untouched evaluation set and a report separating simulation from lab measurements |

**If time runs short**, prioritize capture and replay, sample continuity, packet identity, one reliable calibration method, two-bearing candidates and an honest map. Defer moving-target tracking, additional estimators and visual refinements.

## 4. How to choose a layout

1. Start with the actual saved geometry, an east–west symmetric control, asymmetric parallel pairs and an independently rotated comparison using the same hardware. Use matching station separations, target locations, noise draws and search bounds.
2. Screen baselines of 10–60 m and ranges of 5–80 m from the midpoint. Include all 36 ten-degree sectors and multiple range bands. Test 8–17 cm spacing plus the measured fixture, phase noise of 2–30° and residual timing uncertainty of 5–500 ns. These are stress ranges. For a smaller site, also report the physically accessible footprint separately.
3. Compare one, two and three beacons under the same losses, clock drift and target positions. Model beacon position through reception, survey and calibration errors. Moving a perfectly known, noiseless reference cannot change the target's geometric range difference. Compare clean line-of-sight placement with poor reception at one station.
4. Rank by successful, accurate fixes across all attempts, wrong confident fixes, difficult sectors, position error and credible area. Use fresh layouts and seeds to confirm the ranking. Keep a backup deployment.
5. Print both layouts with coordinates, antenna order, heading, beacon IDs and locations, cable labels, calibration points and held-out target points. If the site boundaries are unknown, label coordinates as candidate layouts.

**Decision rule for the GUI**  
Show both angular branches at each receiver, the signed TDoA uncertainty band and every connected part of the 95% spatial region. Label the operating mode, data age and reasons for rejecting measurements. Keep separate regions when timing is weak. Never use the centroid of distant alternatives as a fix. If a region is cut by the map boundary, expand the search or flag it.

## 5. Why timing needs a site-specific test

The following ideal checks use equal headings and array midpoints as timing references. Distances are metres. Signed TDoA is arrival at RX2 minus arrival at RX1. These numbers were calculated from geometry, with no RF evidence implied.

| RX1 | RX2 | Candidate locations with matching ideal phase | Expected TDoA | What the test checks |
|---|---|---|---|---|
| (0, 0) | (20, 0) | (10, 20) and (10, −20) | 0 and 0 ns | Even perfect timing leaves a mirror pair |
| (0, 0) | (20, 10) | (10, 20) and (3.3333, −6.6667) | −27.414 and +53.759 ns | A separation of 81.174 ns gives timing useful leverage |
| (0, 0) | (20, 10) | (10, 9) and (12, 10.8) | −11.354 and −27.034 ns | The same layout can give only 15.68 ns of separation |

With exact bearings, equal prior weights and unbiased Gaussian timing noise, 95% correct nearest-candidate selection requires timing standard deviation below about the gap divided by 3.29. The last two examples give **24.7 ns** and **4.8 ns** respectively. These are ideal decision limits, not predicted radio performance. Real phase noise, bias and reflections require full simulation and held-out measurements. Nearby hypotheses can merge into a single useful region.

## 6. Four-hour lab card

Prepare the laptops or Pis, receiver software, antennas, power, mounts, tape or laser, network, spare storage and firmware builds beforehand. Check the permitted RF settings for the actual site before transmitting. Verify the active board, packet mode, frequency, bandwidth, spreading factor, packet period and power from each transmitter. Never assume flash settings match the source.

| Elapsed | Action | Save before moving on |
|---|---|---|
| 0–20 min | Survey the setup, label antenna A/B and verify both dual streams | Coordinates, photos or sketch, serials, gains and configuration snapshot |
| 20–40 min | Record both stations at once, replay immediately and inspect counters, clipping and phase | First readable IQ pair, packet logs, gap report and storage rate |
| 40–70 min | With two units, budget 5 min each for B1 and B2 alone, 15 min interleaved and 5 min for dropout and recovery. Keep the selected periodic references active afterward | Clock drift, held-out phase and timing residuals by ID, matched rate, reference age and recovery time |
| 70–95 min | Place the target at a surveyed calibration point, then a different validation point | Both phase and timing offsets, independent errors, calibration epoch |
| 95–125 min | Test known bearings in front and behind both stations and near endfire | Angular residuals, ambiguity examples, SNR and coherence |
| 125–155 min | Test known positive, negative and near-zero range differences | Bias, spread, tail errors and the resulting hybrid eligibility decision |
| 155–210 min | Visit at least eight diverse azimuth sectors first, then fill in weak directions and alternate ranges | Ground truth, attempts including misses, raw windows and every candidate region |
| 210–240 min | Repeat a reference point, test restart or beacon loss, copy results and replay a second file | Recovery evidence, manifest, verified backup and notes |

Plan 16–24 points and 50–100 packet attempts per point only if airtime and walking time permit. Measure actual usable packet rate before committing. Four channels of complex signed 16-bit IQ at 2 MS/s require **32 MB/s total**, about **1.92 GB per minute** or **115.2 GB per hour** in decimal units. Use short continuous captures plus triggered windows and periodic unbiased windows to retain missed detections.

### Stop conditions and fallbacks

- **Timing fails or drifts.** Keep valid calibrated phase regions. Save timing diagnostics and IQ for offline investigation.
- **Phase fails.** Show only available constraints. One TDoA band cannot supply a unique 2D fix.
- **Packet pairing fails.** Save each station separately with counters and ground truth. Do not combine different packets.
- **Receiver restarts or samples disappear.** Start a new epoch, invalidate affected calibration and repeat the known reference before trusting fixes.
- **Live processing is slow.** Protect acquisition, record gaps and replay offline. Do not discard the difficult cases from the evaluation.

## 7. Final evaluation

Compare beacon counts using paired trials, including setup time, reference airtime, recovery from blockage, timing and phase error, usable sectors and false confident fixes. Choose the smallest configuration that meets the targets. If none does, report that result.

Compare legacy AoA, full-azimuth AoA, TDoA-ranked intersections and phase-domain fusion on identical held-out packets. Report all attempts, decoding and pairing yield, phase error, TDoA bias and RMSE, median and 95th-percentile position error, RMSE, region size, empirical coverage, ambiguity, wrong confident fixes and latency. Mark each figure as analytic, simulated or measured.

Initial targets are 10 m position RMSE, 10° angular RMSE and 90% usable sectors. Aim for 5 m and 5° where possible. Report branch ambiguity separately from angular precision. The proposed 10–20 ns timing goal is a benchmark to investigate. A layout that fails must remain visible in the results.

**Final deliverable**  
A rerunnable project, a short launch guide for Windows and Raspberry Pi, two deployment options, a tested recorder and replay path, an uncertainty map, firmware profiles, machine-readable results and a clear list of hardware limitations.
