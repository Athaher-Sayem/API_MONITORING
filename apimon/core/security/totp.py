from __future__ import annotations

import pyotp

from apimon.core.security.crypto import SecretBox


def generate_totp_secret() -> str:
    return pyotp.random_base32()


def provisioning_uri(secret: str, email: str, issuer: str = "APIMon") -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name=issuer)


def verify_totp(secret: str, code: str) -> bool:
    return pyotp.TOTP(secret).verify(code, valid_window=1)


def encrypt_totp_secret(box: SecretBox, secret: str) -> str:
    return box.encrypt(secret) or ""


def decrypt_totp_secret(box: SecretBox, encrypted: str) -> str:
    return box.decrypt(encrypted) or ""
