"""TLS 1.3 contexts with mutual authentication and certificate pinning.

Normal mode: each side trusts ONLY the certificates of paired devices.
Pairing mode: the server does not request a client certificate and the client
does not verify the server; trust is established afterwards by comparing a
short authentication string (see pairing.py).
"""

from __future__ import annotations

import os
import ssl
import tempfile
from collections.abc import Iterable

from .identity import Identity, fingerprint_der


def _load_identity(ctx: ssl.SSLContext, ident: Identity) -> None:
    # ssl needs files; write to private temp files and delete immediately.
    with tempfile.TemporaryDirectory() as d:
        c, k = os.path.join(d, "c.pem"), os.path.join(d, "k.pem")
        for path, data in ((c, ident.cert_pem), (k, ident.key_pem)):
            fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(data)
        ctx.load_cert_chain(c, k)


def _trust(ctx: ssl.SSLContext, trusted_pems: Iterable[bytes]) -> None:
    ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT
    for pem in trusted_pems:
        ctx.load_verify_locations(cadata=pem.decode())


def server_context(ident: Identity, trusted_pems: Iterable[bytes] = (), pairing: bool = False) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    _load_identity(ctx, ident)
    if pairing:
        ctx.verify_mode = ssl.CERT_NONE
    else:
        ctx.verify_mode = ssl.CERT_REQUIRED
        _trust(ctx, trusted_pems)
    return ctx


def client_context(ident: Identity, trusted_pems: Iterable[bytes] = (), pairing: bool = False) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.check_hostname = False
    _load_identity(ctx, ident)
    if pairing:
        ctx.verify_mode = ssl.CERT_NONE
    else:
        ctx.verify_mode = ssl.CERT_REQUIRED
        _trust(ctx, trusted_pems)
    return ctx


def peer_fingerprint(sock: ssl.SSLSocket) -> str | None:
    der = sock.getpeercert(binary_form=True)
    return fingerprint_der(der) if der else None
