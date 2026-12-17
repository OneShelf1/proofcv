"""Security against the Neon dev branch. Each test runs in a rolled-back transaction.

All data is fictional (fixture-style names, +91 0... phones, example.com links).
"""

from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from argon2 import PasswordHasher, Type
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import (
    USER_OWNED_TABLES,
    AIRequest,
    Contact,
    Fact,
    FactStatus,
    FactType,
    FormAnswers,
    InterviewSession,
    ProfileVersion,
    Resume,
    Source,
    SourceKind,
    Suggestion,
    User,
)
from app.db.session import get_session
from app.domain import ContactInfo
from app.security import answers, apikeys, auth, contacts, crypto, deps, passwords, ratelimit

pytestmark = pytest.mark.db

EMAIL = "kavya.rao.fixture@example.com"
PASSWORD = "fictional-pass-123"  # noqa: S105 - test-only, fictional


def _user(session, email: str | None = None) -> User:
    return auth.signup(session, email or f"fixture-{uuid.uuid4().hex[:10]}@example.com", PASSWORD)


# --------------------------------------------------------------------------- auth


def test_signup_stores_only_hash_and_encrypted_email(db_session):
    user = auth.signup(db_session, "  Kavya.Rao.Fixture@Example.com ", PASSWORD)
    db_session.flush()
    row = db_session.execute(
        text("SELECT email_hash, password_hash FROM users WHERE id = :id"), {"id": user.id}
    ).one()
    assert row.email_hash == crypto.email_hash(EMAIL)
    assert row.password_hash.startswith("$argon2id$")
    assert PASSWORD not in row.password_hash

    stored_email = "Kavya.Rao.Fixture@Example.com"
    contact_row = db_session.get(Contact, user.id)
    for token in (contact_row.email_enc, user.email_enc):
        assert token != stored_email.encode() and stored_email.encode() not in token
        assert crypto.decrypt_str(token) == stored_email
    assert auth.login_email(user) == stored_email
    assert contact_row.contact_version == 1
    assert contacts.load_contact(db_session, user.id) == ContactInfo(
        email="Kavya.Rao.Fixture@Example.com"
    )


def test_signup_rejects_duplicate_email_case_insensitively(db_session):
    auth.signup(db_session, EMAIL, PASSWORD)
    with pytest.raises(auth.EmailTaken):
        auth.signup(db_session, EMAIL.upper(), PASSWORD)


def test_signup_rejects_short_password(db_session):
    with pytest.raises(auth.WeakPassword):
        auth.signup(db_session, EMAIL, "123456789")
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(User)
            .where(User.email_hash == crypto.email_hash(EMAIL))
        )
        == 0
    )


def test_signup_records_consent(db_session):
    user = auth.signup(db_session, EMAIL, PASSWORD, consent_version="2026-12")
    assert user.consent_version == "2026-12"
    assert user.consent_at is not None


def test_login_issues_token_for_the_user(db_session):
    user = auth.signup(db_session, EMAIL, PASSWORD)
    token = auth.login(db_session, " KAVYA.rao.fixture@example.com", PASSWORD)
    assert auth.user_id_from_token(token) == user.id


@pytest.mark.parametrize(
    ("email", "password"),
    [(EMAIL, "wrong-password-1"), ("nobody.fixture@example.com", PASSWORD)],
)
def test_login_failures_are_indistinguishable(db_session, monkeypatch, email, password):
    auth.signup(db_session, EMAIL, PASSWORD)
    calls: list[str] = []
    real_verify = passwords.verify_password

    def spy(password_hash: str, candidate: str) -> bool:
        calls.append(password_hash)
        return real_verify(password_hash, candidate)

    monkeypatch.setattr(auth, "verify_password", spy)
    with pytest.raises(auth.InvalidCredentials) as excinfo:
        auth.login(db_session, email, password)
    assert str(excinfo.value) == "invalid email or password"
    # Exactly one real argon2 verify in both cases (the dummy hash for an unknown email).
    assert len(calls) == 1 and calls[0].startswith("$argon2id$")
    if email != EMAIL:
        assert calls[0] == passwords.dummy_hash()


def test_outdated_password_hash_is_upgraded_on_login(db_session):
    user = auth.signup(db_session, EMAIL, PASSWORD)
    weak = PasswordHasher(time_cost=1, memory_cost=8 * 1024, parallelism=1, type=Type.ID)
    user.password_hash = weak.hash(PASSWORD)
    db_session.flush()
    assert passwords.needs_rehash(user.password_hash)
    auth.authenticate(db_session, EMAIL, PASSWORD)
    db_session.expire_all()
    stored = db_session.get(User, user.id).password_hash
    assert not passwords.needs_rehash(stored)
    assert passwords.verify_password(stored, PASSWORD)


def test_signup_race_raises_email_taken_and_keeps_session_usable(db_session, monkeypatch):
    auth.signup(db_session, EMAIL, PASSWORD)
    # The other sign-up wins between our existence check and our insert.
    monkeypatch.setattr(db_session, "scalar", lambda *_a, **_k: None)
    with pytest.raises(auth.EmailTaken):
        auth.signup(db_session, EMAIL.upper(), PASSWORD)
    monkeypatch.undo()
    count = db_session.scalar(
        select(func.count()).select_from(User).where(User.email_hash == crypto.email_hash(EMAIL))
    )
    assert count == 1


def test_login_throttled_after_repeated_failures(db_session):
    auth.signup(db_session, EMAIL, PASSWORD)
    for _ in range(ratelimit.LOGIN_FAILURES_PER_EMAIL):
        with pytest.raises(auth.InvalidCredentials):
            auth.login(db_session, EMAIL, "wrong-password-1", client_ip="192.0.2.1")
    with pytest.raises(HTTPException) as excinfo:  # even the right password is refused now
        auth.login(db_session, EMAIL, PASSWORD, client_ip="192.0.2.1")
    assert excinfo.value.status_code == 429
    assert "Retry-After" in excinfo.value.headers


def test_login_email_survives_contact_changes(db_session):
    user = auth.signup(db_session, EMAIL, PASSWORD)
    contacts.save_contact(db_session, user.id, ContactInfo(name="Kavya Rao"))
    assert contacts.load_contact(db_session, user.id).email is None
    contacts.save_contact(
        db_session, user.id, ContactInfo(name="Kavya Rao", email="kavya.cv@example.com")
    )
    db_session.expire_all()
    assert auth.login_email(db_session.get(User, user.id)) == EMAIL
    assert auth.user_id_from_token(auth.login(db_session, EMAIL, PASSWORD)) == user.id


def test_revoke_sessions_and_change_password(db_session):
    user = auth.signup(db_session, EMAIL, PASSWORD)
    client = _client(db_session)
    old = auth.login(db_session, EMAIL, PASSWORD)
    assert client.get("/me", headers={"Authorization": f"Bearer {old}"}).status_code == 200

    auth.revoke_sessions(db_session, user)
    assert client.get("/me", headers={"Authorization": f"Bearer {old}"}).status_code == 401
    fresh = auth.login(db_session, EMAIL, PASSWORD)
    assert client.get("/me", headers={"Authorization": f"Bearer {fresh}"}).status_code == 200

    with pytest.raises(auth.InvalidCredentials):
        auth.change_password(db_session, user, "wrong-password-1", "new-fictional-pass-456")
    new_token = auth.change_password(db_session, user, PASSWORD, "new-fictional-pass-456")
    assert client.get("/me", headers={"Authorization": f"Bearer {fresh}"}).status_code == 401
    assert client.get("/me", headers={"Authorization": f"Bearer {new_token}"}).status_code == 200
    with pytest.raises(auth.InvalidCredentials):
        auth.login(db_session, EMAIL, PASSWORD)
    auth.login(db_session, EMAIL, "new-fictional-pass-456")


# --------------------------------------------------------------------------- contacts / answers


def test_contact_round_trip_and_version_bump(db_session):
    user = _user(db_session)
    info = ContactInfo(
        name="Kavya Rao",
        email="kavya.rao.fixture@example.com",
        phone="+91 00000 00042",
        city="Pune",
        links=("https://portfolio.example.com/kavya", "https://code.example.com/kavya"),
    )
    contacts.save_contact(db_session, user.id, info)
    assert contacts.load_contact(db_session, user.id) == info
    assert contacts.contact_version(db_session, user.id) == 2  # signup created version 1

    contacts.save_contact(db_session, user.id, info)  # unchanged: no bump
    assert contacts.contact_version(db_session, user.id) == 2

    contacts.save_contact(db_session, user.id, ContactInfo(name="Kavya Rao", city="Mumbai"))
    assert contacts.contact_version(db_session, user.id) == 3
    assert contacts.load_contact(db_session, user.id) == ContactInfo(
        name="Kavya Rao", city="Mumbai"
    )

    raw = db_session.execute(
        text("SELECT name_enc, city_enc, links_enc, email_enc FROM contacts WHERE user_id=:id"),
        {"id": user.id},
    ).one()
    assert b"Kavya" not in raw.name_enc and b"Mumbai" not in raw.city_enc
    assert raw.links_enc is None and raw.email_enc is None


def test_load_contact_none_for_unknown_user(db_session):
    assert contacts.load_contact(db_session, uuid.uuid4()) is None


def test_answers_round_trip_encrypted(db_session):
    user = _user(db_session)
    assert answers.load_answers(db_session, user.id) is None
    saved = answers.save_answers(
        db_session,
        user.id,
        {
            "notice_period_days": 60,
            "current_ctc_lpa": 14.5,
            "expected_ctc_lpa": 20,
            "preferred_cities": ["Pune", "Bengaluru", "Pune"],
            "relocation": True,
            "work_authorization": "indian_citizen",
        },
    )
    loaded = answers.load_answers(db_session, user.id)
    assert loaded == saved
    assert loaded["preferred_cities"] == ["Pune", "Bengaluru"]
    assert loaded["expected_ctc_lpa"] == 20.0
    assert isinstance(loaded["updated_at"], datetime)

    row = db_session.get(FormAnswers, user.id)
    full_lengths = {}
    for column in answers.FIELDS.values():
        token = getattr(row, column)
        assert token is not None and b"Pune" not in token and b"14.5" not in token
        full_lengths[column] = len(token)

    answers.save_answers(db_session, user.id, {"notice_period_days": 0})
    loaded = answers.load_answers(db_session, user.id)
    assert loaded["notice_period_days"] == 0
    assert loaded["current_ctc_lpa"] is None
    assert loaded["preferred_cities"] == []
    # Same stored sizes whether or not (and how) each question was answered.
    row = db_session.get(FormAnswers, user.id)
    assert {c: len(getattr(row, c)) for c in answers.FIELDS.values()} == full_lengths


@pytest.mark.parametrize(
    "bad",
    [
        {"notice_period_days": 181},
        {"notice_period_days": -1},
        {"notice_period_days": "60"},
        {"notice_period_days": True},
        {"current_ctc_lpa": -1},
        {"expected_ctc_lpa": float("nan")},
        {"preferred_cities": "Pune"},
        {"relocation": "yes"},
        {"work_authorization": "citizen"},
        {"date_of_birth": "2000-01-01"},
    ],
)
def test_answers_validation(db_session, bad):
    user = _user(db_session)
    with pytest.raises(ValueError):
        answers.save_answers(db_session, user.id, bad)


# --------------------------------------------------------------------------- api keys


def test_create_key_stores_only_hash_and_prefix(db_session):
    user = _user(db_session)
    plaintext, row = apikeys.create_key(
        db_session, user.id, "ApplyPilot", ["resumes:read", "profile:read"]
    )
    assert plaintext.startswith("pcv_live_")
    assert len(plaintext) == len("pcv_live_") + 43
    assert row.key_hash == apikeys.hash_key(plaintext) and len(row.key_hash) == 64
    assert row.prefix == plaintext[:12]
    assert row.scopes == ["profile:read", "resumes:read"]
    stored = db_session.execute(
        text("SELECT key_hash, prefix, name FROM api_keys WHERE id = :id"), {"id": row.id}
    ).one()
    assert plaintext not in " ".join(stored)


def test_create_key_rejects_unknown_scope_and_bad_name(db_session):
    user = _user(db_session)
    with pytest.raises(ValueError):
        apikeys.create_key(db_session, user.id, "x", ["admin"])
    with pytest.raises(ValueError):
        apikeys.create_key(db_session, user.id, "  ", ["profile:read"])


def test_list_keys_never_returns_hashes(db_session):
    user = _user(db_session)
    other = _user(db_session)
    apikeys.create_key(db_session, user.id, "one", ["profile:read"])
    apikeys.create_key(db_session, user.id, "two", ["answers:read"])
    apikeys.create_key(db_session, other.id, "theirs", ["profile:read"])
    keys = apikeys.list_keys(db_session, user.id)
    assert sorted(k["name"] for k in keys) == ["one", "two"]
    for key in keys:
        assert "key_hash" not in key
        assert set(key) == {
            "id",
            "name",
            "prefix",
            "scopes",
            "created_at",
            "last_used_at",
            "revoked_at",
        }


def test_verify_updates_last_used_and_revoked_key_fails(db_session):
    user = _user(db_session)
    plaintext, row = apikeys.create_key(db_session, user.id, "ApplyPilot", ["profile:read"])
    assert row.last_used_at is None
    assert apikeys.verify_key(db_session, plaintext).id == row.id
    assert row.last_used_at is not None
    assert apikeys.verify_key(db_session, plaintext + "x") is None
    assert apikeys.verify_key(db_session, "pcv_live_" + "b" * 43) is None
    assert apikeys.verify_key(db_session, "not-a-key") is None

    other = _user(db_session)
    assert not apikeys.revoke_key(db_session, other.id, row.id)  # not theirs
    assert apikeys.verify_key(db_session, plaintext) is not None
    assert apikeys.revoke_key(db_session, user.id, row.id)
    assert apikeys.revoke_key(db_session, user.id, row.id)  # idempotent
    assert apikeys.verify_key(db_session, plaintext) is None


def _client(db_session) -> TestClient:
    app = FastAPI()

    @app.get("/profile")
    def profile(p: deps.ApiPrincipal = Depends(deps.require_scopes("profile:read"))):
        return {"user_id": str(p.user_id), "contact": p.has("contact:read")}

    @app.get("/me")
    def me(user: User = Depends(deps.current_user)):
        return {"id": str(user.id)}

    app.dependency_overrides[get_session] = lambda: db_session
    return TestClient(app)


def test_dependencies_against_real_keys_and_tokens(db_session):
    user = _user(db_session)
    plaintext, row = apikeys.create_key(db_session, user.id, "ApplyPilot", ["profile:read"])
    client = _client(db_session)
    ok = client.get("/profile", headers={"Authorization": f"Bearer {plaintext}"})
    assert ok.status_code == 200 and ok.json() == {"user_id": str(user.id), "contact": False}

    apikeys.revoke_key(db_session, user.id, row.id)
    revoked = client.get("/profile", headers={"Authorization": f"Bearer {plaintext}"})
    assert revoked.status_code == 401
    assert revoked.headers["WWW-Authenticate"] == 'Bearer realm="proofcv"'

    token = auth.login(db_session, crypto_email(db_session, user), PASSWORD)
    me = client.get("/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200 and me.json() == {"id": str(user.id)}


def crypto_email(db_session, user: User) -> str:
    return contacts.load_contact(db_session, user.id).email


def test_first_missing_scope_reported_through_real_dependency(db_session):
    user = _user(db_session)
    plaintext, _ = apikeys.create_key(db_session, user.id, "ApplyPilot", ["profile:read"])
    app = FastAPI()

    @app.get("/multi")
    def multi(
        p: deps.ApiPrincipal = Depends(
            deps.require_scopes("profile:read", "contact:read", "answers:read")
        ),
    ):
        return {"ok": True}

    app.dependency_overrides[get_session] = lambda: db_session
    response = TestClient(app).get("/multi", headers={"Authorization": f"Bearer {plaintext}"})
    assert response.status_code == 403
    assert response.json()["detail"] == {"error": "insufficient_scope", "required": "contact:read"}
    assert 'scope="contact:read"' in response.headers["WWW-Authenticate"]


# --------------------------------------------------------------------------- resumes / quota


def _profile_version(db_session, user: User) -> int:
    db_session.add(ProfileVersion(user_id=user.id, version=1, fact_ids=[]))
    db_session.flush()
    return 1


def _resume(db_session, user: User, key_id=None, created_at=None) -> Resume:
    resume = Resume(
        user_id=user.id,
        profile_version=1,
        audience="startup",
        template="fresher",
        sections=[],
        summary=None,
        honesty_report={"passed": True},
        keyword_coverage={"covered": ["Go"], "missing": [], "score": 1.0},
        api_key_id=key_id,
        pdf_template_version="t1",
    )
    if created_at is not None:
        resume.created_at = created_at
    db_session.add(resume)
    db_session.flush()
    return resume


def test_daily_resume_quota_per_key(db_session):
    user = _user(db_session)
    _, key = apikeys.create_key(db_session, user.id, "ApplyPilot", ["resumes:write"])
    _, other_key = apikeys.create_key(db_session, user.id, "Other", ["resumes:write"])
    now = datetime.now(UTC)
    yesterday = now - timedelta(days=1)
    for _ in range(5):
        ratelimit.reserve_daily_resume(db_session, key.id, now=yesterday)  # not today
    for n in range(1, 20):
        assert ratelimit.reserve_daily_resume(db_session, key.id, now=now) == n
    ratelimit.reserve_daily_resume(db_session, other_key.id, now=now)
    assert ratelimit.resumes_today(db_session, key.id, now=now) == 19
    ratelimit.check_daily_resumes(db_session, key.id, now=now)
    assert ratelimit.reserve_daily_resume(db_session, key.id, now=now) == 20
    for check in (ratelimit.check_daily_resumes, ratelimit.reserve_daily_resume):
        with pytest.raises(HTTPException) as excinfo:
            check(db_session, key.id, now=now)
        assert excinfo.value.status_code == 429
        assert excinfo.value.detail["error"] == "daily_resume_limit"
    assert ratelimit.resumes_today(db_session, key.id, now=now) == 20  # a 429 is not counted
    ratelimit.check_daily_resumes(db_session, other_key.id, now=now)
    with pytest.raises(LookupError):
        ratelimit.reserve_daily_resume(db_session, uuid.uuid4())


def test_failed_tailoring_still_counts_toward_daily_quota(db_session):
    user = _user(db_session)
    _profile_version(db_session, user)
    _, key = apikeys.create_key(db_session, user.id, "ApplyPilot", ["resumes:write"])
    db_session.commit()
    ratelimit.reserve_daily_resume(db_session, key.id)  # commits the attempt
    _resume(db_session, user, key.id)
    db_session.rollback()  # tailoring failed (422 or 500): its work is rolled back
    assert ratelimit.resumes_today(db_session, key.id) == 1
    assert (
        db_session.scalar(select(func.count()).select_from(Resume).where(Resume.user_id == user.id))
        == 0
    )


def test_concurrent_reservations_cannot_exceed_limit(db_engine):
    """Real concurrency needs committed rows; the fictional user is deleted afterwards."""
    limit, workers = 5, 12
    with Session(db_engine) as setup:
        user = auth.signup(setup, f"fixture-{uuid.uuid4().hex[:10]}@example.com", PASSWORD)
        _, key = apikeys.create_key(setup, user.id, "ApplyPilot", ["resumes:write"])
        user_id, key_id = user.id, key.id
        setup.commit()
    try:
        barrier = threading.Barrier(workers)
        results: list[object] = []
        lock = threading.Lock()

        def attempt() -> None:
            with Session(db_engine) as session:
                session.execute(text("SELECT 1"))
                barrier.wait(timeout=60)
                try:
                    outcome: object = ratelimit.reserve_daily_resume(session, key_id, limit=limit)
                except HTTPException as exc:
                    outcome = exc.status_code
                with lock:
                    results.append(outcome)

        threads = [threading.Thread(target=attempt) for _ in range(workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=120)
        assert len(results) == workers
        assert sorted(r for r in results if r != 429) == list(range(1, limit + 1))
        assert results.count(429) == workers - limit
        with Session(db_engine) as check:
            assert ratelimit.resumes_today(check, key_id) == limit
    finally:
        with Session(db_engine) as cleanup:
            cleanup.execute(delete(User).where(User.id == user_id))
            cleanup.commit()


def test_resume_cannot_record_another_users_key(db_session):
    user = _user(db_session)
    other = _user(db_session)
    _profile_version(db_session, user)
    _, theirs = apikeys.create_key(db_session, other.id, "theirs", ["resumes:write"])
    with pytest.raises(IntegrityError), db_session.begin_nested():
        _resume(db_session, user, theirs.id)


def test_deleting_a_key_keeps_its_resumes(db_session):
    user = _user(db_session)
    _profile_version(db_session, user)
    _, key = apikeys.create_key(db_session, user.id, "ApplyPilot", ["resumes:write"])
    resume = _resume(db_session, user, key.id)
    db_session.execute(text("DELETE FROM api_keys WHERE id = :id"), {"id": key.id})
    db_session.expire_all()
    kept = db_session.get(Resume, resume.id)
    assert kept is not None and kept.api_key_id is None and kept.user_id == user.id


def test_resume_json_columns_round_trip(db_session):
    user = _user(db_session)
    _profile_version(db_session, user)
    resume = _resume(db_session, user)
    resume_id = resume.id
    db_session.expire_all()
    loaded = db_session.get(Resume, resume_id)
    assert loaded.keyword_coverage == {"covered": ["Go"], "missing": [], "score": 1.0}
    assert loaded.summary is None
    assert loaded.pdf_template_version == "t1"


# --------------------------------------------------------------------------- one-button delete


def test_deleting_a_user_removes_every_user_owned_row(db_session):
    user = _user(db_session)
    bystander = _user(db_session)
    uid = user.id

    contacts.save_contact(db_session, uid, ContactInfo(name="Kavya Rao", city="Pune"))
    answers.save_answers(db_session, uid, {"notice_period_days": 30})
    source = Source(user_id=uid, kind=SourceKind.BRAINDUMP, label="notes", extracted_text="x")
    db_session.add(source)
    db_session.flush()
    fact = Fact(
        user_id=uid,
        type=FactType.SKILL,
        text="Go",
        source_id=source.id,
        status=FactStatus.VERIFIED,
        verified_at=datetime.now(UTC),
    )
    db_session.add(fact)
    db_session.add(ProfileVersion(user_id=uid, version=1, fact_ids=[]))
    db_session.flush()
    _, key = apikeys.create_key(db_session, uid, "ApplyPilot", ["resumes:write"])
    _resume(db_session, user, key.id)
    ratelimit.reserve_daily_resume(db_session, key.id, commit=False)
    db_session.add_all(
        [
            Suggestion(user_id=uid, from_app="applypilot", proposed_fact={"text": "x"}),
            AIRequest(user_id=uid, purpose="extract", provider="none", model="none"),
            InterviewSession(user_id=uid, target_fact_ids=[fact.id], state={"messages": []}),
        ]
    )
    db_session.flush()

    for table in USER_OWNED_TABLES:
        count = db_session.scalar(
            text(f"SELECT count(*) FROM {table} WHERE user_id = :id"),  # noqa: S608
            {"id": uid},
        )
        assert count >= 1, f"setup did not create a {table} row"

    db_session.execute(text("DELETE FROM users WHERE id = :id"), {"id": uid})
    db_session.expire_all()

    for table in USER_OWNED_TABLES:
        count = db_session.scalar(
            text(f"SELECT count(*) FROM {table} WHERE user_id = :id"),  # noqa: S608
            {"id": uid},
        )
        assert count == 0, f"{table} kept rows after the user was deleted"
    # The other user is untouched.
    assert db_session.get(User, bystander.id) is not None
    assert db_session.get(Contact, bystander.id) is not None
