import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import jwt
import pytest

from app.config import Settings, get_settings
from app.security import auth


def test_token_round_trip_and_claims():
    user_id = uuid.uuid4()
    token = auth.issue_token(user_id)
    claims = auth.decode_token(token)
    assert claims["sub"] == str(user_id)
    assert {"exp", "iat", "jti", "iss", "aud", "sv"} <= set(claims)
    assert claims["sv"] == 0
    assert claims["exp"] - claims["iat"] == 30 * 60  # SESSION_TTL_MINUTES=30 in conftest
    assert auth.user_id_from_token(token) == user_id
    assert jwt.get_unverified_header(token)["alg"] == "HS256"


def test_each_token_has_a_unique_jti():
    user_id = uuid.uuid4()
    a = auth.decode_token(auth.issue_token(user_id))
    b = auth.decode_token(auth.issue_token(user_id))
    assert a["jti"] != b["jti"]


def test_expired_token_rejected():
    past = datetime.now(UTC) - timedelta(hours=2)
    token = auth.issue_token(uuid.uuid4(), now=past)
    with pytest.raises(auth.InvalidToken):
        auth.decode_token(token)


def test_token_signed_with_other_secret_rejected():
    other = Settings(_env_file=None, jwt_secret="x" * 40)
    token = auth.issue_token(uuid.uuid4(), settings=other)
    with pytest.raises(auth.InvalidToken):
        auth.decode_token(token)


def _forge(claims, secret=None, algorithm="HS256"):
    secret = secret or get_settings().jwt_secret.get_secret_value()
    return jwt.encode(claims, secret, algorithm=algorithm)


def _base_claims():
    now = datetime.now(UTC)
    return {
        "sub": str(uuid.uuid4()),
        "iat": now,
        "exp": now + timedelta(minutes=5),
        "jti": "abc",
        "iss": auth.JWT_ISSUER,
        "aud": auth.JWT_AUDIENCE,
    }


@pytest.mark.parametrize("missing", ["sub", "exp", "iat", "jti", "iss", "aud"])
def test_token_missing_required_claim_rejected(missing):
    claims = _base_claims()
    del claims[missing]
    with pytest.raises(auth.InvalidToken):
        auth.decode_token(_forge(claims))


def test_token_with_wrong_audience_or_bad_sub_rejected():
    claims = _base_claims() | {"aud": "someone-else"}
    with pytest.raises(auth.InvalidToken):
        auth.decode_token(_forge(claims))
    claims = _base_claims() | {"sub": "not-a-uuid"}
    with pytest.raises(auth.InvalidToken):
        auth.decode_token(_forge(claims))


def test_alg_none_and_garbage_rejected():
    unsigned = jwt.encode(_base_claims(), key=None, algorithm="none")
    for token in (unsigned, "garbage", "", "a.b.c"):
        with pytest.raises(auth.InvalidToken):
            auth.decode_token(token)


@pytest.mark.parametrize("secret", [None, "short"])
def test_missing_or_short_jwt_secret_fails_closed(secret):
    settings = Settings(_env_file=None, jwt_secret=secret)
    with pytest.raises(auth.AuthConfigError):
        auth.issue_token(uuid.uuid4(), settings=settings)
    with pytest.raises(auth.AuthConfigError):
        auth.decode_token("a.b.c", settings=settings)


@pytest.mark.parametrize("password", ["", "short", "123456789", None, "x" * 1025])
def test_weak_passwords_rejected(password):
    with pytest.raises(auth.WeakPassword):
        auth.validate_password(password)


def test_min_length_password_accepted():
    assert auth.validate_password("x" * 10) == "x" * 10


@pytest.mark.parametrize("email", ["", "no-at-sign", "a@b", "a b@example.com", None, "@x.com"])
def test_invalid_emails_rejected(email):
    with pytest.raises(auth.InvalidEmail):
        auth.validate_email(email)


def test_valid_email_is_trimmed():
    assert auth.validate_email("  asha@example.com ") == "asha@example.com"


def test_session_version_claim_and_revocation_check():
    user_id = uuid.uuid4()
    claims = auth.decode_token(auth.issue_token(user_id, session_version=3))
    assert claims["sv"] == 3
    assert auth.token_is_current(claims, SimpleNamespace(session_version=3))
    assert not auth.token_is_current(claims, SimpleNamespace(session_version=4))


def test_non_integer_session_version_is_rejected():
    with pytest.raises(auth.InvalidToken):
        auth.decode_token(_forge(_base_claims() | {"sv": "0"}))
