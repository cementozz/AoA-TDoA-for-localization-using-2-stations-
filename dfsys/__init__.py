"""
dfsys - two-station Direction Finding and Localization (AoA + TDoA).

    station.py    runs on each Raspberry Pi: RSPduo -> channelizer -> packet measurements
    central.py    runs on the laptop: calibration, timing, TDoA, AoA, fusion, web map
    sim.py        a simulated world (two stations, beacon, target) for testing without hardware
"""
