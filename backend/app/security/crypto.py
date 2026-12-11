"""Field-level encryption (PAN and other sensitive identifiers), keyed hashing for lookups, file encryption at rest."""

import hashlib
import hmac
import logging
from functools import cache

from cryptography.fernet import Fernet

from app.config import settings

log = logging.getLogger(__name__)


@cache
def _fernet() -> Fernet:
    key = settings.field_key
    if not key:
        path = settings.data_dir / "field.key"
        if path.exists():
            key = path.read_text().strip()
        else:
            if settings.env == "production":
                raise RuntimeError("BIDGUARD_FIELD_KEY must be set in production.")
            path.parent.mkdir(parents=True, exist_ok=True)
            key = Fernet.generate_key().decode()
            path.write_text(key)
            log.warning("Generated a development field-encryption key at %s", path)
    return Fernet(key.encode() if isinstance(key, str) else key)


def encrypt_text(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt_text(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode()


def encrypt_bytes(data: bytes) -> bytes:
    return _fernet().encrypt(data)


def decrypt_bytes(data: bytes) -> bytes:
    return _fernet().decrypt(data)


def keyed_hash(value: str) -> str:
    """Deterministic HMAC so an encrypted identifier can still be looked up for uniqueness."""
    return hmac.new(settings.hash_key.encode(), value.strip().upper().encode(), hashlib.sha256).hexdigest()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
