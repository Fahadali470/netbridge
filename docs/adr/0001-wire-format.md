# ADR 0001: Wire format

Status: accepted (implemented).

Decision: TCP stream of length-prefixed frames. A kind byte selects a JSON control message or a raw binary chunk.
Control messages share one envelope (`v`, `type`, `id`, `ts`, `seq`, `body`).

Why: three platforms need a format that is trivial to implement twice and easy to debug. Raw binary frames keep file
transfer fast with no encoding overhead and no whole-file buffering.

Alternatives considered:
- Protobuf: compact and typed, but adds a code generator and dependencies on all three platforms; not needed at this message volume.
- JSON only with base64 chunks: simplest, but about 33% larger and extra CPU on phones.
- HTTP/REST or WebSocket: more tooling than needed; request/response style fits push and heartbeat poorly; frame limits and resume are easier on our own framing.

Consequences: we own validation (done, with size limits) and must keep vectors in sync across implementations.
