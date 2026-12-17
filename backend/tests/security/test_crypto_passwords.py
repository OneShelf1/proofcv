import pytest
from cryptography.fernet import Fernet

from app.config import Settings, get_settings
from app.security import crypto, passwords


def test_encrypt_round_trip_and_ciphertext_hides_plaintext():
    token = crypto.encrypt_str("Asha Verma, +91 0000 000 001")
    assert isinstance(token, bytes)
    assert b"Asha" not in token
    assert crypto.decrypt_str(token) == "Asha Verma, +91 0000 000 001"


def test_encryption_is_randomised():
    assert crypto.encrypt_str("same") != crypto.encrypt_str("same")


def test_decrypt_with_other_key_fails_cleanly(monkeypatch):
    token = crypto.encrypt_str("secret value")
    monkeypatch.setenv("ENCRYPTION_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    with pytest.raises(crypto.DecryptionError) as excinfo:
        crypto.decrypt_str(token)
    assert "secret value" not in str(excinfo.value)


def test_tampered_token_fails():
    token = bytearray(crypto.encrypt_str("x"))
    token[-5] ^= 1
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt_str(bytes(token))


@pytest.mark.parametrize("value", [None, "", "   "])
def test_missing_key_fails_closed(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("ENCRYPTION_KEY", raising=False)
    else:
        monkeypatch.setenv("ENCRYPTION_KEY", value)
    settings = Settings(_env_file=None)
    with pytest.raises(crypto.CryptoConfigError, match="ENCRYPTION_KEY is not set"):
        crypto.encrypt_str("x", settings=settings)
    with pytest.raises(crypto.CryptoConfigError):
        crypto.decrypt_str(b"x", settings=settings)
    with pytest.raises(crypto.CryptoConfigError):
        crypto.email_hash("a@example.com", settings=settings)


def test_malformed_key_fails_closed_without_echoing_it():
    settings = Settings(_env_file=None, encryption_key="not-a-fernet-key-hunter2")
    with pytest.raises(crypto.CryptoConfigError) as excinfo:
        crypto.encrypt_str("x", settings=settings)
    assert "hunter2" not in str(excinfo.value)


def test_email_hash_normalises_and_is_keyed():
    h = crypto.email_hash("  Asha.Verma@Example.com ")
    assert h == crypto.email_hash("asha.verma@example.com")
    assert len(h) == 64 and int(h, 16) >= 0
    assert h != crypto.email_hash("other@example.com")
    other = Settings(_env_file=None, encryption_key=Fernet.generate_key().decode())
    assert h != crypto.email_hash("asha.verma@example.com", settings=other)


def test_email_hash_does_not_use_raw_fernet_key():
    import base64
    import hashlib
    import hmac

    key = get_settings().encryption_key.get_secret_value()
    raw = base64.urlsafe_b64decode(key)
    email = "asha.verma@example.com"
    for candidate_key in (raw, key.encode()):
        plain = hmac.new(candidate_key, email.encode(), hashlib.sha256).hexdigest()
        assert crypto.email_hash(email) != plain
    assert crypto.email_hash(email) != hashlib.sha256(email.encode()).hexdigest()


def test_password_hash_is_argon2id_and_verifies():
    hashed = passwords.hash_password("correct horse battery")
    assert hashed.startswith("$argon2id$")
    assert "correct horse" not in hashed
    assert passwords.verify_password(hashed, "correct horse battery")
    assert not passwords.verify_password(hashed, "correct horse battery!")
    assert not passwords.verify_password("not-a-hash", "whatever")
    assert not passwords.needs_rehash(hashed)
    assert passwords.needs_rehash("not-a-hash")


def test_dummy_hash_is_a_real_hash():
    assert passwords.dummy_hash().startswith("$argon2id$")
