import re
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app.main import load_jobs

JOB_KEYS = {
    "id",
    "title",
    "company",
    "location",
    "experience_years",
    "description",
    "must_have_skills",
    "nice_to_have_skills",
    "posted_at",
    "status",
    "source_url",
}
UTC_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def _ids(resp) -> set[str]:
    return {job["id"] for job in resp.json()["data"]}


def test_list_shape(client: TestClient, auth: dict[str, str]) -> None:
    resp = client.get("/api/v1/jobs", headers=auth)
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"data", "next_cursor"}
    assert body["next_cursor"] is None
    assert len(body["data"]) == 8
    posted = [job["posted_at"] for job in body["data"]]
    assert posted == sorted(posted, reverse=True)


def test_every_job_matches_contract(client: TestClient, auth: dict[str, str]) -> None:
    for job in client.get("/api/v1/jobs", headers=auth).json()["data"]:
        assert set(job) == JOB_KEYS
        assert job["id"].startswith("jp_")
        assert set(job["company"]) == {"name", "type", "city"}
        assert job["company"]["type"] in {"startup", "gcc", "mnc", "government"}
        assert set(job["location"]) == {"cities", "remote"}
        assert job["location"]["cities"]
        assert job["location"]["remote"] in {"onsite", "hybrid", "remote"}
        exp = job["experience_years"]
        assert set(exp) == {"min", "max"} and 0 <= exp["min"] <= exp["max"]
        words = len(job["description"].split())
        assert 150 <= words <= 400, (job["id"], words)
        assert "<" not in job["description"]  # plain text, no HTML
        assert job["must_have_skills"] and job["nice_to_have_skills"]
        assert UTC_ISO.match(job["posted_at"])
        assert datetime.fromisoformat(job["posted_at"]).tzinfo == UTC
        assert job["status"] in {"open", "closed", "expired"}
        assert job["source_url"].startswith("https://")


def test_ids_unique() -> None:
    ids = [job.id for job in load_jobs()]
    assert len(ids) == len(set(ids))


def test_audience_mix() -> None:
    by_type: dict[str, int] = {}
    for job in load_jobs():
        by_type[job.company.type] = by_type.get(job.company.type, 0) + 1
    assert by_type == {"startup": 3, "gcc": 3, "mnc": 1, "government": 1}


def test_get_one(client: TestClient, auth: dict[str, str]) -> None:
    resp = client.get("/api/v1/jobs/jp_nordhavn-senior-backend", headers=auth)
    assert resp.status_code == 200
    job = resp.json()
    assert job["id"] == "jp_nordhavn-senior-backend"
    assert job["company"]["type"] == "gcc"
    assert "Kafka" in job["must_have_skills"]


@pytest.mark.parametrize("job_id", ["jp_does-not-exist", "nordhavn-senior-backend", "JP_X"])
def test_unknown_job_is_404(client: TestClient, auth: dict[str, str], job_id: str) -> None:
    resp = client.get(f"/api/v1/jobs/{job_id}", headers=auth)
    assert resp.status_code == 404
    assert resp.json() == {"error": "not_found"}


def test_unknown_route_is_404(client: TestClient, auth: dict[str, str]) -> None:
    resp = client.get("/api/v1/nope", headers=auth)
    assert resp.status_code == 404
    assert resp.json() == {"error": "not_found"}


def test_closed_and_expired_status_values(client: TestClient, auth: dict[str, str]) -> None:
    closed = client.get("/api/v1/jobs/jp_khetisetu-founding-engineer", headers=auth).json()
    expired = client.get("/api/v1/jobs/jp_bdgcl-assistant-manager-it", headers=auth).json()
    assert closed["status"] == "closed"
    assert expired["status"] == "expired"


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("closed", {"jp_khetisetu-founding-engineer"}),
        ("expired", {"jp_bdgcl-assistant-manager-it"}),
    ],
)
def test_status_filter_single(
    client: TestClient, auth: dict[str, str], status: str, expected: set[str]
) -> None:
    resp = client.get("/api/v1/jobs", params={"status": status}, headers=auth)
    assert _ids(resp) == expected


def test_status_open_excludes_closed_and_expired(client: TestClient, auth: dict[str, str]) -> None:
    data = client.get("/api/v1/jobs", params={"status": "open"}, headers=auth).json()["data"]
    assert len(data) == 6
    assert all(job["status"] == "open" for job in data)


@pytest.mark.parametrize(
    ("audience", "count"), [("startup", 3), ("gcc", 3), ("mnc", 1), ("government", 1)]
)
def test_audience_filter(
    client: TestClient, auth: dict[str, str], audience: str, count: int
) -> None:
    data = client.get("/api/v1/jobs", params={"audience": audience}, headers=auth).json()["data"]
    assert len(data) == count
    assert all(job["company"]["type"] == audience for job in data)


def test_filters_combine(client: TestClient, auth: dict[str, str]) -> None:
    resp = client.get(
        "/api/v1/jobs", params={"status": "open", "audience": "startup"}, headers=auth
    )
    assert _ids(resp) == {"jp_nimbuspatra-sde1-fullstack", "jp_rupeeloom-backend-java"}


def test_q_searches_title_skills_and_company(client: TestClient, auth: dict[str, str]) -> None:
    # Every term must appear somewhere in the job (AND match).
    assert _ids(client.get("/api/v1/jobs", params={"q": "manager claims"}, headers=auth)) == {
        "jp_veridian-engineering-manager"
    }
    kafka = _ids(client.get("/api/v1/jobs", params={"q": "KAFKA"}, headers=auth))
    assert "jp_nordhavn-senior-backend" in kafka
    assert "jp_rupeeloom-backend-java" in kafka
    assert "jp_nimbuspatra-sde1-fullstack" not in kafka
    assert _ids(client.get("/api/v1/jobs", params={"q": "rupeeloom"}, headers=auth)) == {
        "jp_rupeeloom-backend-java"
    }


def test_q_combines_with_filters(client: TestClient, auth: dict[str, str]) -> None:
    resp = client.get(
        "/api/v1/jobs", params={"q": "java", "audience": "gcc", "status": "open"}, headers=auth
    )
    ids = _ids(resp)
    assert "jp_nordhavn-senior-backend" in ids
    assert "jp_veridian-engineering-manager" in ids
    assert all(i not in ids for i in ("jp_rupeeloom-backend-java", "jp_bdgcl-assistant-manager-it"))


def test_q_no_match_is_empty_list(client: TestClient, auth: dict[str, str]) -> None:
    body = client.get("/api/v1/jobs", params={"q": "cobol mainframe"}, headers=auth).json()
    assert body == {"data": [], "next_cursor": None}


def test_blank_q_returns_all(client: TestClient, auth: dict[str, str]) -> None:
    assert len(client.get("/api/v1/jobs", params={"q": "  "}, headers=auth).json()["data"]) == 8


@pytest.mark.parametrize("params", [{"status": "draft"}, {"audience": "ngo"}])
def test_invalid_filter_is_422(
    client: TestClient, auth: dict[str, str], params: dict[str, str]
) -> None:
    resp = client.get("/api/v1/jobs", params=params, headers=auth)
    assert resp.status_code == 422
    assert resp.json()["error"] == "invalid_request"
