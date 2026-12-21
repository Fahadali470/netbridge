"""Platform-neutral guidance for allowing NetBridge on trusted private networks."""

from __future__ import annotations


def windows_firewall_guidance() -> str:
    return (
        "If Windows Firewall blocks discovery or connections, open Windows Security → Firewall & network protection "
        "→ Allow an app through firewall. Allow NetBridge on Private networks only. NetBridge discovery uses UDP "
        "47831; the secure TCP listener uses the port shown by the app. Do not enable Public network access."
    )
