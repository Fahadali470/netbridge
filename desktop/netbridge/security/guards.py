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


class PeerRateLimiter:
    """Bounded per-IP token buckets for accepted application connections."""

    def __init__(self, rate_per_sec: float = 2.0, burst: int = 8, max_peers: int = 512, clock=time.monotonic):
        if rate_per_sec <= 0 or burst < 1 or max_peers < 1:
            raise ValueError("rate, burst, and max_peers must be positive")
        self.rate_per_sec, self.burst, self.max_peers, self._clock = rate_per_sec, burst, max_peers, clock
        self._buckets: OrderedDict[str, TokenBucket] = OrderedDict()

    def allow(self, peer: str) -> bool:
        bucket = self._buckets.pop(peer, None)
        if bucket is None:
            while len(self._buckets) >= self.max_peers:
                self._buckets.popitem(last=False)
            bucket = TokenBucket(self.rate_per_sec, self.burst, self._clock)
        self._buckets[peer] = bucket
        return bucket.allow()
