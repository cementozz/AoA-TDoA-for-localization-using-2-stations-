"""Common interface for the two-channel sample sources (real RSPduo or simulator)."""

from __future__ import annotations

import time

from .aligner import PairAligner, RingBuffer2


class TwoChannelSource:
    """A source fills ``self.ring`` with phase-aligned (channel A, channel B) samples."""

    name = "base"

    def __init__(self, cfg, ring_seconds: float = 2.0):
        self.cfg = cfg
        cap = int(max(cfg.block_samples * 4, cfg.output_rate_hz * ring_seconds))
        self.ring = RingBuffer2(cap)
        self.aligner = PairAligner(self.ring)
        self.running = False
        self.session_start = None      # time.time() when the stream (re)started
        self.info: dict = {}           # model, serial, api version...
        self.messages: list[str] = []  # status/events for the GUI log
        self.overload = [False, False]

    @property
    def sample_rate(self) -> float:
        return self.cfg.output_rate_hz

    def log(self, msg: str):
        self.messages.append(time.strftime("%H:%M:%S ") + msg)

    def pop_messages(self) -> list[str]:
        m, self.messages = self.messages, []
        return m

    def start(self):
        raise NotImplementedError

    def stop(self):
        raise NotImplementedError

    def set_gain(self, gain_reduction_db: int, lna_state: int):
        pass

    def set_frequency(self, center_hz: float):
        pass
