# ADR 0003: Pairing method

Status: accepted (implemented on desktop).

Decision: short authentication string. Both devices derive a 6-digit code from both certificates and both nonces (with
commit-reveal for the nonces); the users compare codes on screen.

Why: works with no camera, no shared secret and no cloud; unknown devices never get access without a human decision
on both sides.

Alternatives considered:
- Trust on first use without confirmation: rejected, any device on the Wi-Fi could pair.
- Typed PIN shown on one device: needs a secret exchange protocol (PAKE) for safety; more complex.
- QR code: good future option (camera needed, one side only); not excluded.
- Bluetooth/NFC: extra permissions and hardware, not offline-network-only.

Consequences: 6 digits give about 1 in a million per active attempt (visible to users). Needs user attention at both
devices. Documented in IDENTITY_AND_PAIRING.md and THREAT_MODEL.md.
