"""JobPulse client and job resolution, with JobPulse mocked by respx (no network)."""

from __future__ import annotations

import httpx
import pytest
import respx

from app.ai.none import NoneProvider
from app.config import Settings
from app.tailor import (
    InvalidTailorRequest,
    JobClosed,
    JobExpired,
    JobNotFound,
    JobPulseClient,
    JobPulseUnavailable,
    tailor_resume,
)
from app.tailor.service import resolve_job
from tests.tailor.conftest import JOBPULSE_TEST_KEY, JOBPULSE_TEST_URL
from tests.tailor.helpers import FakeProvider, stub_jobs

JOBS = stub_jobs()
OPEN_ID = "jp_rupeeloom-backend-java"
CLOSED_ID = "jp_khetisetu-founding-engineer"
EXPIRED_ID = "jp_bdgcl-assistant-manager-it"


def _settings(**overrides) -> Settings:
    values = {"jobpulse_base_url": JOBPULSE_TEST_URL, "jobpulse_api_key": JOBPULSE_TEST_KEY}
    values.update(overrides)
    return Settings(_env_file=None, **values)


def _url(job_id: str) -> str:
    return f"{JOBPULSE_TEST_URL}/api/v1/jobs/{job_id}"


@respx.mock
def test_get_job_returns_an_open_job_and_sends_the_key():
    route = respx.get(_url(OPEN_ID)).mock(return_value=httpx.Response(200, json=JOBS[OPEN_ID]))
    job = JobPulseClient(_settings()).get_job(OPEN_ID)
    assert job["id"] == OPEN_ID
    assert route.called
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {JOBPULSE_TEST_KEY}"


@respx.mock
def test_get_job_refuses_closed_and_expired_jobs():
    respx.get(_url(CLOSED_ID)).mock(return_value=httpx.Response(200, json=JOBS[CLOSED_ID]))
    respx.get(_url(EXPIRED_ID)).mock(return_value=httpx.Response(200, json=JOBS[EXPIRED_ID]))
    client = JobPulseClient(_settings())
    with pytest.raises(JobClosed) as closed:
        client.get_job(CLOSED_ID)
    assert closed.value.job_id == CLOSED_ID
    with pytest.raises(JobExpired):
        client.get_job(EXPIRED_ID)
    # Reading a closed job for display is allowed.
    assert client.get_job(CLOSED_ID, require_open=False)["status"] == "closed"


@respx.mock
def test_get_job_404_is_job_not_found():
    respx.get(_url("jp_missing-job")).mock(
        return_value=httpx.Response(404, json={"error": "not_found"})
    )
    with pytest.raises(JobNotFound):
        JobPulseClient(_settings()).get_job("jp_missing-job")


@respx.mock
def test_malformed_job_id_is_not_found_without_a_request():
    route = respx.get(url__startswith=JOBPULSE_TEST_URL)
    with pytest.raises(JobNotFound):
        JobPulseClient(_settings()).get_job("../admin")
    assert not route.called


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500, json={"error": "boom"}),
        httpx.Response(401, json={"error": "unauthorized"}),
        httpx.Response(200, text="<html>not json</html>"),
        httpx.Response(200, json={"id": OPEN_ID}),  # not a job
        httpx.Response(200, json={**JOBS[OPEN_ID], "id": "jp_some-other-job"}),
    ],
)
@respx.mock
def test_bad_upstream_answers_are_unavailable(response):
    respx.get(_url(OPEN_ID)).mock(return_value=response)
    with pytest.raises(JobPulseUnavailable) as error:
        JobPulseClient(_settings()).get_job(OPEN_ID)
    assert JOBPULSE_TEST_KEY not in str(error.value)


@respx.mock
def test_network_errors_are_unavailable():
    respx.get(_url(OPEN_ID)).mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(JobPulseUnavailable):
        JobPulseClient(_settings()).get_job(OPEN_ID)
    respx.get(_url(OPEN_ID)).mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(JobPulseUnavailable):
        JobPulseClient(_settings()).get_job(OPEN_ID)


def test_unconfigured_jobpulse_is_unavailable():
    with pytest.raises(JobPulseUnavailable):
        JobPulseClient(_settings(jobpulse_base_url=None)).get_job(OPEN_ID)
    with pytest.raises(JobPulseUnavailable):
        JobPulseClient(_settings(jobpulse_api_key=None)).get_job(OPEN_ID)


@respx.mock
def test_list_jobs_passes_filters_and_skips_malformed_jobs():
    route = respx.get(f"{JOBPULSE_TEST_URL}/api/v1/jobs").mock(
        return_value=httpx.Response(
            200, json={"data": [JOBS[OPEN_ID], {"id": "broken"}], "next_cursor": None}
        )
    )
    jobs = JobPulseClient(_settings()).list_jobs(status="open", audience="startup", q="java")
    assert [j["id"] for j in jobs] == [OPEN_ID]
    params = route.calls.last.request.url.params
    assert params["status"] == "open" and params["audience"] == "startup" and params["q"] == "java"
    with pytest.raises(ValueError):
        JobPulseClient(_settings()).list_jobs(status="draft")


@respx.mock
def test_list_jobs_bad_shape_is_unavailable():
    respx.get(f"{JOBPULSE_TEST_URL}/api/v1/jobs").mock(
        return_value=httpx.Response(200, json=[JOBS[OPEN_ID]])
    )
    with pytest.raises(JobPulseUnavailable):
        JobPulseClient(_settings()).list_jobs()


# ---- through tailor_resume: the job is checked before any AI call or database access


@pytest.mark.parametrize(
    ("job_id", "response", "error"),
    [
        (CLOSED_ID, httpx.Response(200, json=JOBS[CLOSED_ID]), JobClosed),
        (EXPIRED_ID, httpx.Response(200, json=JOBS[EXPIRED_ID]), JobExpired),
        ("jp_unknown-job", httpx.Response(404, json={"error": "not_found"}), JobNotFound),
        (OPEN_ID, httpx.Response(503), JobPulseUnavailable),
    ],
)
@respx.mock
def test_tailor_resume_rejects_bad_jobs_before_any_ai_call(job_id, response, error):
    respx.get(_url(job_id)).mock(return_value=response)
    provider = FakeProvider(draft={"summary": None, "sections": []})
    with pytest.raises(error):
        tailor_resume(
            None,  # never reached: the job is refused first
            "00000000-0000-0000-0000-000000000001",
            job_id=job_id,
            audience="startup",
            provider=provider,
            settings=_settings(),
        )
    assert provider.calls == []


def test_exactly_one_of_job_id_and_description():
    with pytest.raises(InvalidTailorRequest):
        resolve_job(job_id=None, job_description=None)
    with pytest.raises(InvalidTailorRequest):
        resolve_job(job_id=OPEN_ID, job_description="x" * 80)
    with pytest.raises(InvalidTailorRequest):
        resolve_job(job_id=None, job_description="too short")


@pytest.mark.parametrize(("audience", "pages"), [("recruiter", 2), ("startup", 3)])
def test_invalid_audience_or_pages(audience, pages):
    with pytest.raises(InvalidTailorRequest):
        tailor_resume(
            None,
            "00000000-0000-0000-0000-000000000001",
            job_description="Backend engineer, Java and Spring Boot, 3 years. " * 3,
            audience=audience,
            max_pages=pages,
            provider=NoneProvider(),
        )
