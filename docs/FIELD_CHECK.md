# First radio session · 23 December 2026

**Ready for a controlled experiment. Accuracy and transmitter interoperability remain unverified.** Use the new LoRa v1 path. The old run_df launchers and uppercase B and T transmitter presets use FSK. The old local configuration does not configure the LoRa server.

For Windows use the [numbered launchers](../TOMORROW_START_HERE.md) and [current verification report](../HARDWARE_READINESS_REPORT.md).

## Before the lab

Use a fresh checkout on each machine. The GitHub backup does not update an existing laptop copy or flash a board. Follow [the setup guide](START.md) for Python 3.12, the SDRplay driver, native receiver library and the board-specific build. From the repository root in the prepared Python environment run

```sh
python -m tools.field_rehearsal
python -m digital.prepare --init --seconds 30
```

The rehearsal uses about 730 MB of temporary storage per case and requires 1.2 GB free. It generates simulated IQ and contacts only a local server. Expect two resolved hybrid cases and one ambiguous phase-only case, all with replay_agrees true. The initializer creates field.local.json. If the file already exists, inspect it in place. Never use the example coordinates as the site survey.

## First 15 minutes on site

1. Measure both midpoints, headings and A/B spacing. For a north-facing pair put B east of A. Set field.local.json to the actual common frequency, run number, station positions, headings, spacing, B1 coordinates and calibration target point. Remove unused beacons. Set timing_enabled to false. Keep the calibration point distinct from the validation position.
2. On the laptop run `python -m digital.view --listen 0.0.0.0 --profile field.local.json` on a trusted, isolated LAN. Open http://127.0.0.1:8090 using the actual port printed in the terminal. Enter the temporary key. On each receiver run `python -m dfsys.station --central http://LAPTOP_IP:PORT --key TEMPORARY_KEY --id 1 --record recordings` with the actual values and a unique ID, 1 or 2. Use --serial to distinguish two receivers sharing a machine.
3. Check gain, overload and stream continuity. Start receivers before transmitters. Only on an authorized test setup, use v1 on the approved channel, power and cadence. For run 42, B1 is `V 1 1 42` and the target is `V 2 101 42`. These start transmissions. Stagger them, check status with s and stop with o. The tested build boots off. These periodic transmitters have no automatic common slot clock.
4. Record 30 seconds, then use Ctrl+C to stop the stations cleanly. Budget 0.96 GB per station per 30 s. Check both manifests and replay the two folders before spending time on a survey. See [replay commands](START.md). If packets do not decode, preserve paired IQ, check the radio mode, actual frequency, run ID, antenna order and overlap. The acquisition search covers about ±4.5 kHz carrier offset. Save the evidence even when the map has no point.
5. Restart and recalibrate after stopping. Wait for at least four matched references spanning a second and five stable subsequent target pairs at the calibration point. Press Finish calibration while fresh pairs are arriving. Record the last calibration sequence for replay. Move to a different surveyed point. Check both angle branches and compare measured delay against (distance to A2 minus distance to A1) divided by the speed of light. Test both signs and near zero.
6. Only after reference and validation residuals support timing, set timing_enabled to true, restart the server and stations with the new key and repeat calibration. Reject unstable timing. Use phase-only regions if timing is weak. An ambiguous result is valid. Repeat with a second independently located reference if available.

## Audit of the original findings

| Finding | Status in the v1 path |
|---|---|
| TDoA disabled | Supported, explicitly off in the field template. Hybrid timing has a physical bound and uncertainty limit. |
| Sample discontinuities | Detected jumps reset calibration and pairing. Wrap and injected jumps have digital tests. Physical resets still need measurement. |
| Frequency-dependent bias | Avoided by using one shared channel. No cross-frequency correction is claimed. |
| Packet matching | CRC and version checks, role, device, run, boot and sequence identify the same emission on both receivers. |
| Angle synchronization | Surveyed headings are required. A single reference estimates phase offset given a heading. |
| LoRa processing | Energy detection opens a window, followed by chirp acquisition, frequency compensation, FFT decoding, CRC and waveform fitting. Independent board waveform verification is open. |
| Spacing | Configurable. The example is 16 cm. At 869.525 MHz half a wavelength is 17.24 cm. Measure the fixture. |
| Mixed target emissions | The LoRa engine uses one paired target key per solve. The legacy FSK method still differs. |
| Incomplete calibration | Live CLI requires a surveyed target point and explicit timing mode. Finish requires a fresh valid target and at least five stable pairs. An epoch change resets corrections. Reference validity checks remain in phase-only mode. |
| Multipath | Signal checks reject some echoes. A blocked direct path passed all three tested waveform quality checks with about 305 ns bias. |
| Confidence | Multiple regions and withholding are implemented. The north-facing nominal 95% region covered 92.3% in simulation. Shared error remains a risk. |
| Real impairments | Synthetic two-station IQ, server and replay were tested. Physical radios, Windows/Pi performance and field accuracy remain open. |

## What the rehearsal covers

The [rehearsal](../tools/field_rehearsal.py) injects synthetic 2 MS/s A/B streams into each station's aligner and uses its normal ring, detector, demodulator, local HTTP link, calibration and storage. It compares all matched target identities, regions, timing and fixes against a different replay block size. It bypasses physical callbacks, the live sender queue and actual Wi-Fi. The results are [recorded here](../results/full/field_rehearsal.jsonl). It is a separate check from [the milestone suite](../results/full/RUN.md). See [remaining algorithm work](FINDINGS.md) before claiming full-circle performance.
