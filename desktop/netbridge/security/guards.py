"""Replay protection and rate limiting."""

from __future__ import annotations

import time
from collections import OrderedDict

from netbridge.net.protocol import Message, ProtocolError

MAX_CLOCK_SKEW_MS = 60_000


class ReplayError(ProtocolError):
    pass


class ReplayGuard:
    """Per-connection: seq must strictly increase, ts within skew, id not repeated."""

    def __init__(self, max_skew_ms: int = MAX_CLOCK_SKEW_MS, id_cache: int = 4096, now_ms=None):
        self._last_seq = -1
        self._ids: OrderedDict[str, None] = OrderedDict()
        self._max_ids = id_cache
        self._skew = max_skew_ms
        self._now = now_ms or (lambda: int(time.time() * 1000))

    def check(self, msg: Message) -> None:
        if abs(self._now() - msg.ts) > self._skew:
            raise ReplayError("timestamp outside allowed window")
        if msg.seq <= self._last_seq:
            raise ReplayError("sequence number not increasing")
        if msg.id in self._ids:
            raise ReplayError("duplicate message id")
        self._last_seq = msg.seq
        self._ids[msg.id] = None
        if len(self._ids) > self._max_ids:
            self._ids.popitem(last=False)


class TokenBucket:
    def __init__(self, rate_per_sec: float, burst: int, clock=time.monotonic):
        self.rate, self.capacity, self._clock = rate_per_sec, float(burst), clock
        self._tokens, self._t = float(burst), clock()

    def allow(self, cost: float = 1.0) -> bool:
        now = self._clock()
        self._tokens = min(self.capacity, self._tokens + (now - self._t) * self.rate)
        self._t = now
        if self._tokens >= cost:
            self._tokens -= cost
            return True
        return False
