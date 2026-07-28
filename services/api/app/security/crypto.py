"""Application-level envelope for credentials stored in Postgres.

The database only receives opaque authenticated ciphertext.  A key identifier
is stored with it so operators can prepend a new key and rotate credentials
without an outage.
"""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Any

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from ..config import settings


class SecretConfigurationError(RuntimeError):
    pass


def _raw_keys() -> list[str]:
    # First key writes; all keys decrypt. This supports no-downtime rotation.
    values = [part.strip() for part in settings.secret_key.split(",") if part.strip()]
    if not values:
        raise SecretConfigurationError(
            "SREAGENT_SECRET_KEY or SREAGENT_SECRET_KEY_FILE is required before "
            "credentials can be stored."
        )
    return values


def _fernet(raw: str) -> Fernet:
    derived = base64.urlsafe_b64encode(hashlib.sha256(raw.encode("utf-8")).digest())
    return Fernet(derived)


def _keyring() -> MultiFernet:
    return MultiFernet([_fernet(raw) for raw in _raw_keys()])


def encrypt_json(value: dict[str, Any] | None) -> bytes | None:
    if not value:
        return None
    payload = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return _keyring().encrypt(payload)


def decrypt_json(value: bytes | memoryview | None) -> dict[str, Any]:
    if not value:
        return {}
    raw = bytes(value)
    try:
        return json.loads(_keyring().decrypt(raw))
    except (InvalidToken, json.JSONDecodeError) as exc:
        raise SecretConfigurationError(
            "Stored credentials cannot be decrypted with the configured key."
        ) from exc
