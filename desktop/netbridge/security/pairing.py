"""Pairing helpers: short authentication string (SAS) and expiring sessions."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field

PAIRING_TTL_SECONDS = 120


def compute_sas(fp_a: str, fp_b: str, nonce_a: str, nonce_b: str) -> str:
    """6-digit code both users compare. Order-independent in (fp_a, nonce_a)/(fp_b, nonce_b)
    pairs so both devices compute the same value, binding the code to both certificates."""
    parts = sorted([(fp_a, nonce_a), (fp_b, nonce_b)])
    data = "|".join(f"{fp}:{n}" for fp, n in parts).encode()
    digest = hashlib.sha256(b"netbridge-sas-v1|" + data).digest()
    return f"{int.from_bytes(digest[:4], 'big') % 1_000_000:06d}"


def new_nonce() -> str:
    return secrets.token_hex(16)


@dataclass
class PairingSession:
    local_fp: str
    remote_fp: str
    local_nonce: str = field(default_factory=new_nonce)
    remote_nonce: str = ""
    created: float = field(default_factory=time.monotonic)
    ttl: float = PAIRING_TTL_SECONDS
    local_confirmed: bool = False
    remote_confirmed: bool = False
    _clock: Callable[[], float] = time.monotonic

    def expired(self) -> bool:
        return self._clock() - self.created > self.ttl

    def sas(self) -> str:
        if not self.remote_nonce:
            raise ValueError("remote nonce not set")
        return compute_sas(self.local_fp, self.remote_fp, self.local_nonce, self.remote_nonce)

    def confirm_local(self, user_code: str | None = None) -> None:
        """User pressed 'codes match'. Optionally verify a typed code."""
        if self.expired():
            raise PairingExpired("pairing session expired")
        if user_code is not None and not hmac.compare_digest(user_code, self.sas()):
            raise PairingFailed("code mismatch")
        self.local_confirmed = True

    def confirm_remote(self) -> None:
        if self.expired():
            raise PairingExpired("pairing session expired")
        self.remote_confirmed = True

    def complete(self) -> bool:
        if self.expired():
            raise PairingExpired("pairing session expired")
        return self.local_confirmed and self.remote_confirmed


class PairingExpired(Exception):
    pass


class PairingFailed(Exception):
    pass
