from __future__ import annotations

import base64
import hashlib
import hmac
import os
from typing import Optional

PBKDF2_ITERATIONS = 200_000
KEY_LENGTH = 32


def derive_password_key(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS,
        dklen=KEY_LENGTH,
    )


def create_password_record(password: str) -> tuple[str, str]:
    salt = os.urandom(16)
    key = derive_password_key(password, salt)
    return (
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(key).decode("ascii"),
    )


def create_nonce() -> bytes:
    return os.urandom(16)


def compute_auth(key: bytes, nonce: bytes) -> str:
    return hmac.new(key, nonce, hashlib.sha256).hexdigest()


def verify_auth(key: bytes, nonce: bytes, received: Optional[str]) -> bool:
    if not received:
        return False
    expected = compute_auth(key, nonce)
    return hmac.compare_digest(expected, received)
