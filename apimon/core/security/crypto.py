from __future__ import annotations

import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from apimon.core.config import Settings


def generate_fernet_key() -> str:
    return Fernet.generate_key().decode("ascii")


def load_or_create_secret_key(settings: Settings) -> str:
    if settings.secret_key:
        return settings.secret_key
    data_dir: Path = settings.ensure_dirs()
    key_path = data_dir / "secret.key"
    if key_path.exists():
        return key_path.read_text(encoding="utf-8").strip()
    key = generate_fernet_key()
    key_path.write_text(key, encoding="utf-8")
    try:
        os.chmod(key_path, 0o600)
    except OSError:  # pragma: no cover - platform dependent
        pass
    return key


class SecretBox:
    """Fernet-backed encryption for secrets stored at rest."""

    def __init__(self, key: str | bytes) -> None:
        key_bytes = key.encode("ascii") if isinstance(key, str) else key
        try:
            self._fernet = Fernet(key_bytes)
        except Exception as exc:  # pragma: no cover - invalid key path
            raise ValueError("Invalid encryption key") from exc

    @classmethod
    def from_key(cls, key: str) -> SecretBox:
        return cls(key)

    @classmethod
    def from_settings(cls, settings: Settings) -> SecretBox:
        return cls(load_or_create_secret_key(settings))

    def encrypt(self, plaintext: str | None) -> str | None:
        if plaintext is None:
            return None
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")

    def decrypt(self, ciphertext: str | None) -> str | None:
        if ciphertext is None:
            return None
        try:
            return self._fernet.decrypt(ciphertext.encode("ascii")).decode("utf-8")
        except InvalidToken as exc:
            raise ValueError("Stored secret could not be decrypted") from exc

    def encrypt_json(self, value: str | None) -> str | None:
        return self.encrypt(value)
