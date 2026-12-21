"""Device identity: EC P-256 key + self-signed certificate.

Private keys are stored in the OS credential vault when an available secure
keyring backend exists. Otherwise they use a 0600 file on POSIX (ACL-protected
user data directory on Windows). Legacy key files are migrated to keyring.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

KEYRING_SERVICE = "NetBridge/device-identity"


def _keyring_username(cert_path: Path) -> str:
    return hashlib.sha256(str(cert_path.resolve()).encode("utf-8")).hexdigest()


def _keyring_get(cert_path: Path) -> bytes | None:
    try:
        import keyring

        backend = keyring.get_keyring()
        if getattr(backend, "priority", 0) <= 0:
            return None
        value = keyring.get_password(KEYRING_SERVICE, _keyring_username(cert_path))
        return value.encode("utf-8") if value else None
    except Exception:
        return None


def _keyring_set(cert_path: Path, key_pem: bytes) -> bool:
    try:
        import keyring

        backend = keyring.get_keyring()
        if getattr(backend, "priority", 0) <= 0:
            return False
        username = _keyring_username(cert_path)
        keyring.set_password(KEYRING_SERVICE, username, key_pem.decode("utf-8"))
        # Verify persistence before deleting or skipping the protected file.
        return keyring.get_password(KEYRING_SERVICE, username) == key_pem.decode("utf-8")
    except Exception:
        return False


def fingerprint_der(der: bytes) -> str:
    return hashlib.sha256(der).hexdigest()


def fingerprint_pem(pem: bytes | str) -> str:
    if isinstance(pem, str):
        pem = pem.encode()
    cert = x509.load_pem_x509_certificate(pem)
    return fingerprint_der(cert.public_bytes(serialization.Encoding.DER))


@dataclass
class Identity:
    cert_pem: bytes
    key_pem: bytes
    device_id: str

    @property
    def short_id(self) -> str:
        return self.device_id[:12]


def _generate(name: str) -> Identity:
    key = ec.generate_private_key(ec.SECP256R1())
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"netbridge-{name}")])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                key_cert_sign=True,
                crl_sign=False,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    cert_pem = cert.public_bytes(serialization.Encoding.PEM)
    key_pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    return Identity(cert_pem, key_pem, fingerprint_pem(cert_pem))


def load_or_create(directory: Path, name: str = "device") -> Identity:
    directory.mkdir(parents=True, exist_ok=True)
    cert_p, key_p = directory / "identity.crt", directory / "identity.key"
    if cert_p.exists():
        cert_pem = cert_p.read_bytes()
        key_pem = _keyring_get(cert_p)
        if key_pem is None and key_p.exists():
            key_pem = key_p.read_bytes()
            if _keyring_set(cert_p, key_pem):
                key_p.unlink()
        if key_pem is not None:
            return Identity(cert_pem, key_pem, fingerprint_pem(cert_pem))
    ident = _generate(name)
    cert_p.write_bytes(ident.cert_pem)
    if not _keyring_set(cert_p, ident.key_pem):
        fd = os.open(key_p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(ident.key_pem)
    return ident
