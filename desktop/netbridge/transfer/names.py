"""Safe file names and collision-free finalization for received files."""

from __future__ import annotations

import os
import re
import unicodedata
from pathlib import Path

_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
_BAD_CHARS = re.compile(r'[<>:"|?*\x00-\x1f\x7f]')
# bidirectional controls can make "evil\u202Efdp.exe" look like "evilexe.pdf"
_BIDI = re.compile("[\u202a-\u202e\u2066-\u2069\u200e\u200f]")


def sanitize_filename(name: str, max_bytes: int = 255) -> str:
    """Return a name that is safe to create on Windows, Linux and Android. Never contains a path."""
    name = unicodedata.normalize("NFC", name)
    name = re.split(r"[\\/]", name)[-1]  # drop any directory part, both separator styles
    name = _BIDI.sub("", name)
    name = _BAD_CHARS.sub("_", name)
    name = name.strip(" ").rstrip(". ")
    if name in ("", ".", ".."):
        name = "file"
    stem = name.split(".", 1)[0]
    if stem.upper() in _RESERVED:
        name = "_" + name
    return _truncate(name, max_bytes)


def _truncate(name: str, max_bytes: int) -> str:
    if len(name.encode("utf-8")) <= max_bytes:
        return name
    stem, dot, ext = name.rpartition(".")
    if not dot or len(ext.encode("utf-8")) > 32 or not stem:
        stem, ext = name, ""
    else:
        ext = "." + ext
    budget = max_bytes - len(ext.encode("utf-8"))
    while stem and len(stem.encode("utf-8")) > budget:
        stem = stem[:-1]
    return (stem or "file") + ext


def candidates(name: str):
    yield name
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem:
        stem, ext = name, ""
    else:
        ext = "." + ext
    n = 1
    while True:
        yield f"{stem} ({n}){ext}"
        n += 1


def validate_rel_path(rel_path: str) -> tuple[str, ...]:
    """Validate and sanitize a relative path into safe per-segment names.

    Raises ValueError for absolute paths, drive prefixes, NUL bytes, empty segments, or '.' / '..'.
    """
    if not isinstance(rel_path, str) or not rel_path or "\x00" in rel_path:
        raise ValueError("empty or NUL relative path")
    if rel_path.startswith(("/", "\\")):
        raise ValueError("absolute path not allowed")
    if len(rel_path) >= 2 and rel_path[1] == ":" and rel_path[0].isalpha():
        raise ValueError("drive prefix not allowed")
    raw_parts = re.split(r"[\\/]", rel_path)
    if any(p in ("", ".", "..") for p in raw_parts):
        raise ValueError("invalid path segment")
    safe = tuple(sanitize_filename(p) for p in raw_parts)
    if len(safe) > 32:
        raise ValueError("directory nesting too deep")
    return safe


def finalize_unique_rel(tmp: Path, base_dir: Path, segments: tuple[str, ...], max_tries: int = 10_000) -> Path:
    """Create safe subdirectories under base_dir (refusing symlinks) and finalize tmp uniquely."""
    if not segments:
        raise ValueError("segments must not be empty")
    cur = Path(base_dir)
    cur.mkdir(parents=True, exist_ok=True)
    for seg in segments[:-1]:
        cur = cur / seg
        if cur.is_symlink() or (cur.exists() and not cur.is_dir()):
            raise OSError(f"unsafe destination path component: {seg}")
        cur.mkdir(mode=0o755, exist_ok=True)
    return finalize_unique(tmp, cur, segments[-1], max_tries=max_tries)


def finalize_unique(tmp: Path, directory: Path, name: str, max_tries: int = 10_000) -> Path:
    """Move tmp into directory under a name that does not exist yet (case-insensitive), never overwriting.
    Uses a hard link (atomic, fails if the target exists) and falls back to exclusive-create + rename
    on filesystems without hard links."""
    directory = Path(directory)
    for i, cand in enumerate(candidates(name)):
        if i >= max_tries:
            raise FileExistsError("could not find a free file name")
        taken = {n.lower() for n in os.listdir(directory)}
        if cand.lower() in taken:
            continue
        target = directory / cand
        try:
            os.link(tmp, target)
        except FileExistsError:
            continue
        except OSError:  # no hard link support (e.g. FAT/exFAT)
            try:
                fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                continue
            os.close(fd)
            os.replace(tmp, target)
            return target
        os.unlink(tmp)
        return target
    raise FileExistsError("could not find a free file name")
