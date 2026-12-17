"""Encryption at rest (Fernet) and the keyed email hash.

``ENCRYPTION_KEY`` is a Fernet key (``Fernet.generate_key()``: 32 random bytes, url-safe
base64). Everything fails closed: with no key, or a malformed one, every call raises
:class:`CryptoConfigError` and nothing is stored in clear.

The email hash is an HMAC-SHA256 keyed with a sub-key derived from ``ENCRYPTION_KEY`` by HKDF
(separate ``info`` label), so the Fernet key itself is never used as an HMAC key. Error
messages never include the key or the plaintext.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
from dataclasses import dataclass
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.config import Settings, get_settings

_EMAIL_HASH_INFO = b"proofcv/email-hash/v1"
_EMAIL_HASH_SALT = b"proofcv"


class CryptoConfigError(RuntimeError):
    """ENCRYPTION_KEY is missing or malformed. Nothing can be encrypted or decrypted."""


class DecryptionError(ValueError):
    """A token could not be decrypted: wrong key, tampered or not a Fernet token."""


@dataclass(frozen=True)
class _Keys:
    fernet: Fernet
    email_hmac_key: bytes


@lru_cache(maxsize=4)
def _derive(raw_key: str) -> _Keys:
    try:
        key_bytes = base64.urlsafe_b64decode(raw_key.encode("ascii"))
        fernet = Fernet(raw_key.encode("ascii"))
    except (ValueError, binascii.Error, UnicodeEncodeError):
        # Never echo the key.
        raise CryptoConfigError(
            "ENCRYPTION_KEY is not a valid Fernet key (32 url-safe base64-encoded bytes); "
            "generate one with cryptography.fernet.Fernet.generate_key()"
        ) from None
    email_key = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=_EMAIL_HASH_SALT, info=_EMAIL_HASH_INFO
    ).derive(key_bytes)
    return _Keys(fernet=fernet, email_hmac_key=email_key)


def _keys(settings: Settings | None = None) -> _Keys:
    settings = settings or get_settings()
    if settings.encryption_key is None or not settings.encryption_key.get_secret_value().strip():
        raise CryptoConfigError(
            "ENCRYPTION_KEY is not set: refusing to store or read contact data and form answers"
        )
    return _derive(settings.encryption_key.get_secret_value().strip())


def check_configured(settings: Settings | None = None) -> None:
    """Raise :class:`CryptoConfigError` unless ENCRYPTION_KEY is usable (for startup checks)."""
    _keys(settings)


def encrypt_str(value: str, *, settings: Settings | None = None) -> bytes:
    if not isinstance(value, str):
        raise TypeError("encrypt_str takes a str")
    return _keys(settings).fernet.encrypt(value.encode("utf-8"))


def decrypt_str(token: bytes, *, settings: Settings | None = None) -> str:
    keys = _keys(settings)
    try:
        return keys.fernet.decrypt(bytes(token)).decode("utf-8")
    except (InvalidToken, TypeError, UnicodeDecodeError):
        raise DecryptionError("could not decrypt value (wrong ENCRYPTION_KEY or corrupt)") from None


def normalise_email(email: str) -> str:
    return email.strip().lower()


def email_hash(email: str, *, settings: Settings | None = None) -> str:
    """HMAC-SHA256 hex of the trimmed, lower-cased email (64 chars)."""
    key = _keys(settings).email_hmac_key
    return hmac.new(key, normalise_email(email).encode("utf-8"), hashlib.sha256).hexdigest()
