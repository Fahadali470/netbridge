"""File type, MIME type, and human-readable size helpers."""

from __future__ import annotations

import mimetypes
from pathlib import Path

_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".ico", ".heic", ".avif", ".tiff"}
_VIDEO_EXT = {".mp4", ".mkv", ".webm", ".avi", ".mov", ".m4v", ".flv", ".wmv"}
_AUDIO_EXT = {".mp3", ".wav", ".flac", ".ogg", ".opus", ".aac", ".m4a", ".wma"}
_ARCHIVE_EXT = {".zip", ".tar", ".gz", ".bz2", ".xz", ".zst", ".7z", ".rar", ".deb", ".rpm", ".apk", ".aab"}
_DOC_EXT = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".odp", ".txt", ".md", ".rtf", ".csv"}
_CODE_EXT = {
    ".py",
    ".kt",
    ".kts",
    ".java",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".c",
    ".cpp",
    ".h",
    ".hpp",
    ".rs",
    ".go",
    ".sh",
    ".ps1",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".xml",
    ".html",
    ".css",
    ".sql",
}
_EXEC_EXT = {".exe", ".msi", ".appimage", ".bin", ".so", ".dll"}


def classify_file(name: str) -> tuple[str, str]:
    """Return (category, mime_type) for a filename."""
    ext = Path(name).suffix.lower()
    mime, _ = mimetypes.guess_type(name)
    mime_str = mime or "application/octet-stream"

    if ext in _IMAGE_EXT or mime_str.startswith("image/"):
        return "Image", mime_str
    if ext in _VIDEO_EXT or mime_str.startswith("video/"):
        return "Video", mime_str
    if ext in _AUDIO_EXT or mime_str.startswith("audio/"):
        return "Audio", mime_str
    if ext in _ARCHIVE_EXT:
        return "Archive", mime_str
    if ext in _DOC_EXT:
        return "Document", mime_str
    if ext in _CODE_EXT:
        return "Code", mime_str
    if ext in _EXEC_EXT:
        return "Executable", mime_str
    if mime_str.startswith("text/"):
        return "Document", mime_str
    return "File", mime_str


def format_size(num_bytes: int) -> str:
    """Format byte count using IEC units (B, KiB, MiB, GiB, TiB)."""
    if num_bytes < 1024:
        return f"{num_bytes} B"
    val = float(num_bytes)
    for unit in ("KiB", "MiB", "GiB", "TiB"):
        val /= 1024.0
        if val < 1024.0 or unit == "TiB":
            return f"{val:.1f} {unit}"
    return f"{num_bytes} B"
