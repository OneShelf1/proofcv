"""The DB-test guard proves the connection is the dev branch, not just that a label says so."""

from __future__ import annotations

from contextlib import contextmanager

from tests.privacy.conftest import connected_to_dev_branch

FAKE_DEV_ID = "br-fixture-dev-000001"
FAKE_PROD_ID = "br-fixture-prod-000002"


class _FakeEngine:
    def __init__(self, branch_id: str | None, *, fail: bool = False):
        self.branch_id = branch_id
        self.fail = fail
        self.queries: list[str] = []

    @contextmanager
    def connect(self):
        if self.fail:
            raise OSError("host unreachable")
        engine = self

        class _Conn:
            def scalar(self, statement):
                engine.queries.append(str(statement))
                return engine.branch_id

        yield _Conn()


def test_matching_branch_id_passes(monkeypatch):
    monkeypatch.setenv("NEON_BRANCH_ID", FAKE_DEV_ID)
    engine = _FakeEngine(FAKE_DEV_ID)
    assert connected_to_dev_branch(engine) == (True, "")
    assert "neon.branch_id" in engine.queries[0]


def test_stale_label_with_another_branch_is_refused(monkeypatch):
    monkeypatch.setenv("NEON_BRANCH", "dev")
    monkeypatch.setenv("NEON_BRANCH_ID", FAKE_DEV_ID)
    ok, reason = connected_to_dev_branch(_FakeEngine(FAKE_PROD_ID))
    assert not ok
    assert FAKE_PROD_ID not in reason and FAKE_DEV_ID not in reason  # never printed


def test_non_neon_or_unreachable_or_unset_is_refused(monkeypatch):
    monkeypatch.setenv("NEON_BRANCH_ID", FAKE_DEV_ID)
    assert connected_to_dev_branch(_FakeEngine(None))[0] is False
    assert connected_to_dev_branch(_FakeEngine(FAKE_DEV_ID, fail=True))[0] is False
    monkeypatch.setenv("NEON_BRANCH_ID", "")
    assert connected_to_dev_branch(_FakeEngine(FAKE_DEV_ID))[0] is False
