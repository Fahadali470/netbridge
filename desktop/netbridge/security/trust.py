"""Persistent store of paired devices (JSON, atomic writes, 0600). Phase 6 may move this into SQLite."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .identity import fingerprint_pem


class TrustStoreError(Exception):
    pass


class TrustStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._devices: dict[str, dict] = {}
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self._devices = {k: v for k, v in data["devices"].items()}
                for fp, d in self._devices.items():
                    if fingerprint_pem(d["pem"]) != fp:
                        raise TrustStoreError(f"certificate does not match id for {fp[:12]}")
            except TrustStoreError:
                raise
            except Exception as e:
                raise TrustStoreError(f"cannot read trust store {self.path}: {e}") from e

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "devices": self._devices}, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    def add(self, info: dict, pem: bytes) -> str:
        fp = fingerprint_pem(pem)
        self._devices[fp] = {
            "pem": pem.decode(),
            "name": info.get("name", ""),
            "os": info.get("os", ""),
            "device_type": info.get("device_type", ""),
            "paired_at": int(time.time()),
            "blocked": False,
        }
        self._save()
        return fp

    def remove(self, fp: str) -> bool:
        if self._devices.pop(fp, None) is None:
            return False
        self._save()
        return True

    def set_blocked(self, fp: str, blocked: bool) -> None:
        if fp not in self._devices:
            raise KeyError(fp)
        self._devices[fp]["blocked"] = blocked
        self._save()

    def get(self, fp: str) -> dict | None:
        return self._devices.get(fp)

    def pem(self, fp: str) -> bytes:
        return self._devices[fp]["pem"].encode()

    def list(self) -> dict[str, dict]:
        return dict(self._devices)

    def apply_to(self, node) -> None:
        for fp, d in self._devices.items():
            node.trust(d["pem"].encode())
            if d["blocked"]:
                node.block(fp)
