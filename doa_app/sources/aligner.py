"""
Sample alignment of the two RSPduo streams.

In Dual-Tuner mode the API delivers tuner A and tuner B through two separate
callbacks. Each call carries ``params->firstSampleNum`` (32-bit counter of the
first sample in the buffer). For a phase measurement the two channels MUST be
paired sample-by-sample: a 1-sample slip at a 50 kHz baseband tone and 2 MS/s
already rotates the measured phase by 360*50e3/2e6 = 9 degrees.

``PairAligner`` therefore matches blocks by sample number (not by arrival order),
discards any non-overlapping part, and appends the aligned pairs to a ring buffer
from which the DSP reads the most recent N samples.
"""

from __future__ import annotations

import threading
from collections import deque

import numpy as np

_MOD = 1 << 32


def _signed_diff(a: int, b: int) -> int:
    """(a - b) for 32-bit wrapping counters, as a signed integer."""
    d = (a - b) % _MOD
    return d - _MOD if d >= (_MOD >> 1) else d


class RingBuffer2:
    """Two-channel complex64 ring buffer (thread safe)."""

    def __init__(self, capacity: int):
        self.capacity = int(capacity)
        self.buf = np.zeros((2, self.capacity), dtype=np.complex64)
        self.write = 0
        self.filled = 0
        self.total = 0
        self.lock = threading.Lock()
        # Time base for TDoA: (ring index, device sample number) at every discontinuity.
        # The device sample number is the RSPduo's own sample counter (firstSampleNum,
        # unwrapped to 64 bit), i.e. time on the receiver's clock = sample / fs.
        self.marks: deque = deque(maxlen=4096)

    def mark(self, dev_sample: int):
        """The next pushed sample has this device sample number."""
        with self.lock:
            if self.marks:
                ri, ds = self.marks[-1]
                if ds + (self.total - ri) == dev_sample:
                    return                       # contiguous - no new mark needed
            self.marks.append((self.total, int(dev_sample)))

    def contiguous_length(self, start, n):
        """Stop at the first discontinuity even when opposite jumps cancel."""
        with self.lock:
            for index, _ in self.marks:
                if index > start:
                    return min(n, index - start)
        return n

    def dev_sample(self, ring_index: int) -> int | None:
        """Device sample number of the sample at absolute ring index (None if unknown)."""
        with self.lock:
            for ri, ds in reversed(self.marks):
                if ri <= ring_index:
                    return ds + (ring_index - ri)
        return None

    def push(self, a: np.ndarray, b: np.ndarray):
        n = len(a)
        if n == 0:
            return
        with self.lock:
            if n >= self.capacity:
                a, b, n = a[-self.capacity:], b[-self.capacity:], self.capacity
            end = self.write + n
            if end <= self.capacity:
                self.buf[0, self.write:end] = a
                self.buf[1, self.write:end] = b
            else:
                k = self.capacity - self.write
                self.buf[0, self.write:] = a[:k]
                self.buf[1, self.write:] = b[:k]
                self.buf[0, :n - k] = a[k:]
                self.buf[1, :n - k] = b[k:]
            self.write = end % self.capacity
            self.filled = min(self.capacity, self.filled + n)
            self.total += n

    def latest(self, n: int) -> np.ndarray | None:
        """Return the most recent n samples as a (2, n) array, or None if not enough."""
        with self.lock:
            if self.filled < n:
                return None
            start = (self.write - n) % self.capacity
            if start + n <= self.capacity:
                return self.buf[:, start:start + n].copy()
            k = self.capacity - start
            return np.concatenate([self.buf[:, start:], self.buf[:, :n - k]], axis=1)

    def read_from(self, pos: int, n: int) -> tuple[np.ndarray | None, int]:
        """
        Read n samples starting at absolute sample index ``pos`` (0 = first sample ever
        pushed). If pos is older than what is still buffered, it is moved forward.
        Returns (data or None if fewer than n are available, new position).
        """
        with self.lock:
            oldest = self.total - self.filled
            if pos < oldest:
                pos = oldest
            if self.total - pos < n:
                return None, pos
            back = self.total - pos                       # samples between pos and the newest
            start = (self.write - back) % self.capacity
            if start + n <= self.capacity:
                out = self.buf[:, start:start + n].copy()
            else:
                k = self.capacity - start
                out = np.concatenate([self.buf[:, start:], self.buf[:, :n - k]], axis=1)
            return out, pos + n

    def clear(self):
        with self.lock:
            self.write = 0
            self.filled = 0


class PairAligner:
    """Pairs channel-A and channel-B blocks by their firstSampleNum."""

    MAX_PENDING = 64  # blocks per channel before we give up waiting for the partner

    def __init__(self, ring: RingBuffer2):
        self.ring = ring
        self.pending = (deque(), deque())  # (start, ndarray) per channel
        self.lock = threading.Lock()
        self.next_expected = [None, None]
        self.stats = {"resets": 0, "paired": 0, "dropped": 0, "gaps": 0, "ab_offset": 0}
        self._wrap_base = 0            # 32-bit firstSampleNum -> 64-bit device sample number
        self._last_raw = None
        self.gap_log: deque = deque(maxlen=20)   # (channel, expected, got, n) diagnostics

    def _unwrap(self, raw: int) -> int:
        if self._last_raw is not None and raw < self._last_raw - (_MOD >> 1):
            self._wrap_base += _MOD
        elif self._last_raw is not None and raw > self._last_raw + (_MOD >> 1):
            return self._wrap_base - _MOD + raw          # late sample from before a wrap
        self._last_raw = raw
        return self._wrap_base + raw

    def reset(self):
        with self.lock:
            self.pending[0].clear()
            self.pending[1].clear()
            self.next_expected = [None, None]
            self.ring.clear()
            self.stats["resets"] += 1

    def push(self, ch: int, first_sample: int, data: np.ndarray):
        with self.lock:
            exp = self.next_expected[ch]
            if exp is not None and _signed_diff(first_sample, exp) != 0:
                self.stats["gaps"] += 1
                self.gap_log.append((ch, int(exp), int(first_sample), len(data)))
            self.next_expected[ch] = (first_sample + len(data)) % _MOD
            q = self.pending[ch]
            q.append([first_sample, data])
            if len(q) > self.MAX_PENDING:
                _, dropped = q.popleft()
                self.stats["dropped"] += len(dropped)
            self._match()

    def _match(self):
        qa, qb = self.pending
        while qa and qb:
            sa, da = qa[0]
            sb, db = qb[0]
            d = _signed_diff(sa, sb)
            self.stats["ab_offset"] = d
            if d > 0:                      # B starts earlier -> drop B's head
                drop = min(d, len(db))
                self._consume(qb, drop)
                self.stats["dropped"] += drop
                continue
            if d < 0:                      # A starts earlier -> drop A's head
                drop = min(-d, len(da))
                self._consume(qa, drop)
                self.stats["dropped"] += drop
                continue
            n = min(len(da), len(db))
            self.ring.mark(self._unwrap(sa))
            self.ring.push(da[:n], db[:n])
            self.stats["paired"] += n
            self._consume(qa, n)
            self._consume(qb, n)

    @staticmethod
    def _consume(q: deque, n: int):
        start, data = q[0]
        if n >= len(data):
            q.popleft()
        else:
            q[0] = [(start + n) % _MOD, data[n:]]
