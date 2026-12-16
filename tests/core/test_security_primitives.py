from pathlib import Path

import pytest

from apimon.core.config import Settings
from apimon.core.security.crypto import SecretBox, load_or_create_secret_key
from apimon.core.security.passwords import hash_password, verify_password
from apimon.core.security.tokens import generate_token, hash_token


def test_password_hash_roundtrip_and_salt():
    first = hash_password("correct horse battery")
    second = hash_password("correct horse battery")
    assert first != second
    assert verify_password("correct horse battery", first)
    assert not verify_password("wrong password", first)


def test_secret_box_roundtrip_and_tamper_detection():
    box = SecretBox.from_key(load_or_create_secret_key(Settings(data_dir=Path("/tmp/x"), secret_key=None)))
    encrypted = box.encrypt("smtp-secret")
    assert encrypted != "smtp-secret"
    assert box.decrypt(encrypted) == "smtp-secret"
    with pytest.raises(ValueError):
        box.decrypt(encrypted[:-2] + "xx")


def test_key_file_is_created_once(tmp_path: Path):
    settings = Settings(data_dir=tmp_path, secret_key=None)
    first = load_or_create_secret_key(settings)
    second = load_or_create_secret_key(settings)
    assert first == second
    assert (tmp_path / "secret.key").exists()


def test_token_hash_is_stable_and_not_plaintext():
    token = generate_token()
    assert token != hash_token(token)
    assert hash_token(token) == hash_token(token)
