# What the digital tests establish

## Which geometry should go to the lab?

Start with two parallel north-facing pairs staggered in east and north. In the screen the best parallel layout used 50 m separation with the receiver-to-receiver line 20.58° north of east. For an origin at RX1 this puts RX2 about 46.81 m east and 17.58 m north. This is a candidate for a site that can fit it. Measure the actual installation. A fixed 45° angle or a beacon on that line is unnecessary.

The program screened 29 layouts. Both finalists then saw the same 10,800 independent held-out target locations, 100 per 10° sector in each of three distance bands from the receiver midpoint. Trial positions were drawn uniformly in radius within each band. The two layouts differ in separation, inclination and heading, so this test cannot isolate the effect of rotation. Timing errors were independent zero-mean Gaussian with 20 ns standard deviation. Phase errors used 10° standard deviation. This is phase noise, not bearing error. Timing refers to channel A. The 96 m search radius, 3 m grid and uniform spatial prior matter.

| Metric | North-facing pairs | Rotated pairs |
|---|---:|---:|
| Baseline and angle from east | 50 m at 20.58° | 60 m at 64.43° |
| Broadside headings | 0°, 0° | +35°, −35° |
| Phase only, accepted within 10 m / all | 15.27% | 22.38% |
| Hybrid, accepted within 10 m / all | 52.63% | 52.40% |
| Nominal 95% Wilson interval | 51.69–53.57% | 51.46–53.34% |
| Hybrid withheld | 41.43% | 43.66% |
| Issued fixes worse than 10 m | 642 | 426 |
| RMSE on issued fixes | 7.11 m | 6.10 m |
| 95th percentile on issued fixes | 13.66 m | 11.64 m |
| Nominal 95% region contains nearest truth cell | 92.30% | 92.48% |
| Usable 10° sectors out of 36 at 5–25 m | 22 | 25 |
| Usable sectors at 25–50 m | 10 | 12 |
| Usable sectors at 50–80 m | 0 | 0 |

A usable sector required at least 90 successes out of 100. No finalist reached the 90% usable-sector goal. Neither is a proven winner. Test the near band first. The map uses a finer 1 m mesh and reports region mass relative to the model and survey assumptions. The nominal contour slightly undercovered truth. A green point alone is insufficient evidence of accuracy.

[Validation](../results/full/m1/validation.csv) · [Sector table](../results/full/m1/sectors.csv) · [Survey and timing sensitivity](../results/full/m1/timing.csv) · [Intersection baselines on a smaller subset](../results/full/m1/legacy_subset.csv)

## How many beacons?

Use B1 to establish a working path, then test a separately surveyed B2 with a different obstruction path. Try B3 for independent disagreement checks. The [reference study](../results/full/m1/beacon_comparison.csv) deliberately biases and blocks B1, using ten 60-second runs per configuration at fixed reference airtime. With diverse paths the following are averages of per-run results. RMSE is conditional on a valid clock prediction.

| IDs | Mean valid predictions out of 50 | Timing RMSE | Phase RMSE |
|---|---:|---:|---:|
| B1 | 37.9 | 74.65 ns | 21.96° |
| B2 | 50.0 | 7.42 ns | 2.12° |
| B3 | 50.0 | 8.67 ns | 1.43° |
| B1 + B2 | 37.7 | 9.13 ns | 1.99° |
| All three | 48.4 | 10.44 ns | 2.70° |

Two disagreeing paths can cost availability. A third can restore it under one fault. B2 alone performed well in this particular scenario because the scenario spared it. The experiment does not rank real beacons. It was separate from the position campaign. Additional transmitters calibrate the same receiver pair and do not add an independent target TDoA.

## What the new packet changes

The [wire specification and test vector](Codex_LoRa_Master_Prompt.md) identify a transmission by version, role, device, experiment, boot and sequence. The CRC protects packet integrity. An echo carries the same identity. The receiver derives timing at the first downchirp from channel A's sample index and fitted fractional part. The reference model subtracts the surveyed geometric delay before estimating offset and drift. Phase uses B relative to A at each station. Network delivery never sets propagation time.

The 125 kHz profile has a reciprocal bandwidth of 8 µs. A 250 kS/s complex sample spans 4 µs. Subsample fitting on a clean known signal can estimate a single arrival more precisely. It does not establish that two arrivals separated by tens of nanoseconds can be distinguished. In [the 27-trial echo experiment](../results/full/m4/multipath.csv), a blocked direct path left an apparently clean reflected signal, with about 305 ns timing bias, or about 91 m of apparent path difference. The physical bound can reject some of these cases. A smaller bias can still select a wrong region.

## Papers and next experiments

- [A Hybrid AOA and TDOA-Based Localization Method Using Only Two Stations](https://onlinelibrary.wiley.com/doi/10.1155/2021/5512395) studies two-station hybrid geometry. Use its localization formulation for comparison, while retaining ambiguous front and rear solutions from this hardware.
- [Investigation of the Performance of TDoA-Based Localization Over LoRaWAN in Theory and Practice](https://www.mdpi.com/1424-8220/20/19/5464) motivates separating clear-path timestamp scatter from obstructed-path bias. Measure both in the same surveyed geometry.
- [OwLL](https://www.witechlab.com/papers/owll-ipsn2021.pdf) models multipath across frequencies. A follow-up could compare frequency diversity against the single-channel experiment after measuring receiver phase and delay transfer. Do not transfer the paper's performance claims to these radios.
- The supplied paper on phase-center determination motivates checking effective antenna reference points and cable order. The switched parasitic arrays are outside this two-monopole configuration.

## Remaining work

The independent RF or third-party LoRa vector check is open. The transmitter uses periodic starts, without a common hardware slot clock. Carrier search is limited to ±4.5 kHz. No calibrated multi-frequency combination is implemented. Test independent clocks, near collisions, missed slots and fading over longer sessions. Unresolved echoes, front/back ambiguity, biased reference paths and extreme endfire remain failure modes. The study does not yet give a full waveform-level position campaign, empirical independent confidence calibration, bracketing interpolation comparison or per-beacon held-out position and uncertainty analysis.

The v1 map is a separate page served by the existing central HTTP code. Live diagnostics include the latest reference records, active IDs, sample epoch, signal fit and receiver counts. Full station traces, detailed per-beacon exclusion weights, an interactive geometry editor and automatic hardware scheduling remain open. Capture preserves raw IQ. Replay recomputes decoded keys and exports frame JSON. It requires both original profiles to agree. A prolonged imbalance in station packet counts can exceed the 128-key pairing queue. Validate recordings in short sessions. Repeated tracking of a moving transmitter is deferred.
