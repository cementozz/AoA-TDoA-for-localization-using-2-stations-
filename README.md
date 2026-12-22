# Two-station LoRa localization

**Windows lab session** · [Start with the numbered launchers](TOMORROW_START_HERE.md) · [Hardware readiness report](HARDWARE_READINESS_REPORT.md). Use 00, 04, 05 and 08 for two local receivers. Check each capture with 09 and replay with 10. Timing stays off until field validation. The 03 map is synthetic. The 22 December Windows regression passed 87 tests.


[Start here for the first radio session and 12-item audit](docs/FIELD_CHECK.md)

A stationary transmitter, two receiving stations and one to three surveyed reference transmitters. Each station uses a coherent A/B pair. No third receiving station or RF switch is required.

**Status** · Experimental software. The simulator searches 360°. Reliable full-circle positioning has not been demonstrated. In a synthetic test with two north-facing pairs, only 52.63% of all trials gave a unique accepted fix within 10 m. Hardware interoperability and timing accuracy remain open.

[Progress and errors](PROGRESS.md) · [Run log](results/full/RUN.md) · [Field guide](docs/START.md) · [Project plan](docs/LoRa_Field_Plan.md) · [Next Codex session](docs/Codex_LoRa_Master_Prompt.md)

![Simulated fraction of attempts within 10 metres and position error by layout](results/full/m1/coverage.png)

## Open the map

Download [map.html](results/full/m5/map.html) using GitHub's **Download raw file** button and open it locally. It works offline. Select the mirror case to see two regions. Enable test truth to compare the two. The display withholds the point when there is no unique answer. No antenna or server is needed.

## Verify the software

Use Python 3.12, g++ or clang++ on PATH or the ziglang Python package, and a Chromium browser. Run from the repository root in a fresh virtual environment.

```sh
python -m pip install -r requirements-digital.txt
python -m playwright install chromium
python run_digital.py --resume
python -m digital.view
```

The runner checks M0 to M6 in sequence. The final gate repeats the full pytest suite with the smoke-size simulation. On failure, inspect the corresponding M*.log, fix the issue and repeat the same command. For a quick rehearsal use `python run_digital.py --preset smoke`. For a specific stopping point add `--until 3`. Set DF_CHROMIUM to an executable path to use an existing Chromium. Open rehearsal.local.html after generating the map.

The [measurement campaign](results/full/m1/validation.csv), [LoRa IQ fit](results/full/m3/css.json), [echo tests](results/full/m4/multipath.csv) and [host timing](results/full/m5/benchmark.json) answer different questions. Software tests cannot certify a physical site. See [interpretation and limitations](docs/FINDINGS.md).

## Project history

This public backup holds source, synthetic results, build instructions, tests and a technical log. Keep local keys, survey coordinates, actual runs and hardware serial numbers private. The generated RUN.md updates at each gate. AGENTS.md directs subsequent Codex work to update PROGRESS.md and verify a push to this repository at every checkpoint. Running the tests alone makes no external changes.

[System report in LaTeX](docs/report/LoRa_Localization.tex) · [Supplementary simulation](docs/report/burst_study.py)
