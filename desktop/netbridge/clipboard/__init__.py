"""Clipboard synchronization and desktop monitoring."""

from .sync import ClipboardError, ClipboardSyncManager, is_sensitive_text

__all__ = ["ClipboardError", "ClipboardSyncManager", "is_sensitive_text"]
