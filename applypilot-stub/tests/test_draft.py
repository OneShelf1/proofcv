from __future__ import annotations

import json

import httpx
import pytest
import respx
from conftest import (
    ANSWERS,
    ANSWERS_KEY,
    API,
    FACTS,
    HONESTY_FAILED,
    JOB,
    JOB_ID,
    JOBPULSE_API,
    JOBPULSE_KEY,
    JOBPULSE_URL,
    MAIN_KEY,
    PDF_BYTES,
    RESUME,
)

from applypilot.cli import (
    EXIT_CONFIG,
    EXIT_ERROR,
    EXIT_HONESTY,
    EXIT_JOB_UNAVAILABLE,
    EXIT_OK,
    EXIT_SUGGESTION_FAILED,
    main,
)
from applypilot.draft import DEFAULT_OUT_DIR, ConfigError, Settings, first_skill_gap


def _mock_proofcv(router: respx.MockRouter, resume=RESUME):
    return {
        "create": router.post(f"{API}/resumes").mock(
            return_value=httpx.Response(201, json=resume)
        ),
        "pdf": router.get(f"{API}/resumes/{resume['id']}/pdf").mock(
            return_value=httpx.Response(
                200,
                content=PDF_BYTES,
                headers={"Content-Type": "application/pdf", "ETag": '"v7-rs_9001"'},
            )
        ),
        "facts": router.get(f"{API}/facts").mock(return_value=httpx.Response(200, json=FACTS)),
        "suggest": router.post(f"{API}/suggestions").mock(
            return_value=httpx.Response(202, json={"id": "sg_55", "status": "pending"})
        ),
        "answers": router.get(f"{API}/answers").mock(
            return_value=httpx.Response(200, json=ANSWERS)
        ),
        "job": router.get(f"{JOBPULSE_API}/jobs/{JOB_ID}").mock(
            return_value=httpx.Response(200, json=JOB)
        ),
    }


def _draft(tmp_path, *extra, audience="startup"):
    args = ["draft", "--job-id", JOB_ID, "--out-dir", str(tmp_path), *extra]
    if audience:
        args += ["--audience", audience]
    return main(args)


def _with_jobpulse(env):
    env.setenv("JOBPULSE_BASE_URL", JOBPULSE_URL)
    env.setenv("JOBPULSE_API_KEY", JOBPULSE_KEY)


def test_happy_path_writes_a_complete_draft(env, tmp_path, capsys):
    with respx.mock(assert_all_called=False) as router:
        routes = _mock_proofcv(router)
        assert _draft(tmp_path) == EXIT_OK

    # 1. resume request
    sent = json.loads(routes["create"].calls.last.request.content)
    assert sent == {"job_id": JOB_ID, "audience": "startup", "max_pages": 1}
    assert routes["create"].calls.last.request.headers["Authorization"] == f"Bearer {MAIN_KEY}"
    assert not routes["job"].called  # JobPulse not configured

    job_dir = tmp_path / JOB_ID
    # 2. PDF saved as received
    assert (job_dir / "resume.pdf").read_bytes() == PDF_BYTES

    # 3. cover letter cites verified facts
    letter = (job_dir / "cover_letter.md").read_text()
    assert "[fact:f_101]" in letter and "[fact:f_102]" in letter
    assert "12,000" in letter

    # 4. exactly one gap suggested (the requirement-style first gap is skipped), and it is pending
    assert routes["suggest"].call_count == 1
    suggestion = json.loads(routes["suggest"].calls.last.request.content)
    assert suggestion == {
        "fact": {"type": "skill", "text": "Kubernetes", "skills": ["Kubernetes"]},
        "reason": "job asked for it",
        "from_app": "applypilot",
    }
    out = capsys.readouterr().out
    assert "status: pending" in out

    # 5. no answers without the answers key
    assert not routes["answers"].called
    assert not (job_dir / "form_answers.json").exists()

    # 6. application log
    record = json.loads((job_dir / "application.json").read_text())
    assert record["resume_id"] == "rs_9001"
    assert record["profile_version"] == 7
    assert record["fact_ids_cited"] == ["f_101", "f_102", "f_103"]
    assert record["resume_fact_ids"] == ["f_101", "f_104", "f_102"]
    assert record["suggestion_id"] == "sg_55"
    assert record["suggestion"]["status"] == "pending"
    assert record["suggestion"]["http_status"] == 202
    assert record["resume"]["pdf_etag"] == '"v7-rs_9001"'
    assert record["form_answers"] is None
    assert record["audience_source"] == "--audience"


def test_audience_comes_from_the_jobpulse_job(env, tmp_path):
    _with_jobpulse(env)
    job = {**JOB, "company": {**JOB["company"], "type": "government"}}
    with respx.mock(assert_all_called=False) as router:
        routes = _mock_proofcv(router)
        routes["job"].mock(return_value=httpx.Response(200, json=job))
        assert _draft(tmp_path, audience=None) == EXIT_OK

    assert routes["job"].calls.last.request.headers["Authorization"] == f"Bearer {JOBPULSE_KEY}"
    sent = json.loads(routes["create"].calls.last.request.content)
    assert sent["audience"] == "government"
    record = json.loads((tmp_path / JOB_ID / "application.json").read_text())
    assert record["audience_source"] == "jobpulse company.type"


def test_audience_flag_overrides_the_job(env, tmp_path):
    _with_jobpulse(env)
    with respx.mock(assert_all_called=False) as router:
        routes = _mock_proofcv(router)
        assert _draft(tmp_path, audience="gcc") == EXIT_OK
    assert json.loads(routes["create"].calls.last.request.content)["audience"] == "gcc"


def test_no_audience_and_no_jobpulse_is_a_config_error(env, tmp_path, capsys):
    with respx.mock(assert_all_called=False) as router:
        routes = _mock_proofcv(router)
        assert _draft(tmp_path, audience=None) == EXIT_CONFIG
    assert not routes["create"].called
    assert "no audience" in capsys.readouterr().err


@pytest.mark.parametrize("status", ["closed", "expired"])
def test_closed_jobpulse_job_stops_before_proofcv(env, tmp_path, status):
    _with_jobpulse(env)
    with respx.mock(assert_all_called=False) as router:
        routes = _mock_proofcv(router)
        routes["job"].mock(return_value=httpx.Response(200, json={**JOB, "status": status}))
        assert _draft(tmp_path, audience=None) == EXIT_JOB_UNAVAILABLE
    assert not routes["create"].called
    assert not (tmp_path / JOB_ID).exists()


def test_jobpulse_skills_choose_the_suggested_gap(env, tmp_path):
    _with_jobpulse(env)
    resume = {
        **RESUME,
        "gaps": [
            {"skill": "Clear written English", "reason": "Not a fact."},
            {"skill": "Terraform", "reason": "No verified fact mentions Terraform."},
        ],
    }
    with respx.mock(assert_all_called=False) as router:
        routes = _mock_proofcv(router, resume=resume)
        assert _draft(tmp_path, audience=None) == EXIT_OK
    sent = json.loads(routes["suggest"].calls.last.request.content)
    assert sent["fact"]["text"] == "Terraform"


def test_honesty_failure_prints_report_and_stops(env, tmp_path, capsys):
    with respx.mock(assert_all_called=False) as router:
        routes = _mock_proofcv(router)
        routes["create"].mock(
            return_value=httpx.Response(
                422, json={"error": "honesty_check_failed", "honesty_report": HONESTY_FAILED}
            )
        )
        assert _draft(tmp_path) == EXIT_HONESTY

    err = capsys.readouterr().err
    assert "honesty check failed" in err
    assert "number_not_in_facts" in err
    for name in ("pdf", "facts", "suggest", "answers"):
        assert not routes[name].called, name
    assert not (tmp_path / JOB_ID).exists()


def test_honesty_report_under_fastapi_detail_is_found(env, tmp_path, capsys):
    with respx.mock(assert_all_called=False) as router:
        routes = _mock_proofcv(router)
        routes["create"].mock(
            return_value=httpx.Response(422, json={"detail": {"honesty_report": HONESTY_FAILED}})
        )
        assert _draft(tmp_path) == EXIT_HONESTY
    assert "10 does not appear in f_101" in capsys.readouterr().err


def test_closed_job_409_stops_without_drafting(env, tmp_path):
    with respx.mock(assert_all_called=False) as router:
        routes = _mock_proofcv(router)
        routes["create"].mock(
            return_value=httpx.Response(409, json={"error": "job_closed", "message": "job closed"})
        )
        assert _draft(tmp_path) == EXIT_JOB_UNAVAILABLE
    assert not (tmp_path / JOB_ID).exists()


def test_expired_job_422_is_job_unavailable(env, tmp_path):
    with respx.mock(assert_all_called=False) as router:
        routes = _mock_proofcv(router)
        routes["create"].mock(
            return_value=httpx.Response(422, json={"detail": {"error": "job_expired"}})
        )
        assert _draft(tmp_path) == EXIT_JOB_UNAVAILABLE


@pytest.mark.parametrize(
    "body",
    [
        {
            "detail": [
                {"loc": ["body", "max_pages"], "msg": "Input should be 1 or 2", "type": "enum"}
            ]
        },
        {"error": "honesty_check_failed", "honesty_report": None},
    ],
)
def test_other_422_is_a_plain_error_not_an_expired_job(env, tmp_path, capsys, body):
    with respx.mock(assert_all_called=False) as router:
        routes = _mock_proofcv(router)
        routes["create"].mock(return_value=httpx.Response(422, json=body))
        assert _draft(tmp_path) == EXIT_ERROR
    err = capsys.readouterr().err
    assert "closed or expired" not in err
    assert "HTTP 422" in err
    if "detail" in body:
        assert "body.max_pages: Input should be 1 or 2" in err


def test_answers_use_only_the_answers_key(env, tmp_path):
    env.setenv("PROOFCV_ANSWERS_KEY", ANSWERS_KEY)
    with respx.mock(assert_all_called=False) as router:
        routes = _mock_proofcv(router)
        assert _draft(tmp_path) == EXIT_OK

    assert routes["answers"].call_count == 1
    assert routes["answers"].calls.last.request.headers["Authorization"] == f"Bearer {ANSWERS_KEY}"
    for name in ("create", "pdf", "facts", "suggest"):
        for call in routes[name].calls:
            assert call.request.headers["Authorization"] == f"Bearer {MAIN_KEY}"

    job_dir = tmp_path / JOB_ID
    assert json.loads((job_dir / "form_answers.json").read_text()) == ANSWERS
    # CTC and notice period stay out of the cover letter and the application log values.
    letter = (job_dir / "cover_letter.md").read_text()
    assert "9.5" not in letter and "CTC" not in letter
    record = json.loads((job_dir / "application.json").read_text())
    assert record["form_answers"]["fields"] == sorted(ANSWERS)
    assert "9.5" not in json.dumps(record)


def test_answers_key_equal_to_main_key_is_refused(env, tmp_path):
    env.setenv("PROOFCV_ANSWERS_KEY", MAIN_KEY)
    with respx.mock(assert_all_called=False) as router:
        routes = _mock_proofcv(router)
        assert _draft(tmp_path) == EXIT_CONFIG
    assert not routes["answers"].called and not routes["create"].called


def test_answers_403_is_skipped_and_the_draft_is_kept(env, tmp_path, capsys):
    env.setenv("PROOFCV_ANSWERS_KEY", ANSWERS_KEY)
    with respx.mock(assert_all_called=False) as router:
        routes = _mock_proofcv(router)
        routes["answers"].mock(
            return_value=httpx.Response(
                403, json={"error": "insufficient_scope", "required": "answers:read"}
            )
        )
        assert _draft(tmp_path) == EXIT_OK
    job_dir = tmp_path / JOB_ID
    assert not (job_dir / "form_answers.json").exists()
    record = json.loads((job_dir / "application.json").read_text())
    assert "answers:read" in record["form_answers"]["skipped"]
    assert "form answers skipped" in capsys.readouterr().err


def test_no_gaps_means_no_suggestion(env, tmp_path):
    resume = {**RESUME, "gaps": []}
    with respx.mock(assert_all_called=False) as router:
        routes = _mock_proofcv(router, resume=resume)
        assert _draft(tmp_path) == EXIT_OK
    assert not routes["suggest"].called
    record = json.loads((tmp_path / JOB_ID / "application.json").read_text())
    assert record["suggestion_id"] is None


def test_requirement_style_gaps_produce_no_suggestion(env, tmp_path):
    resume = {
        **RESUME,
        "gaps": [
            {"skill": "2+ years backend experience", "reason": "No fact states the years."},
            {"skill": "B.Tech in CS", "reason": "No education fact."},
            "Bachelor's degree in Computer Science or equivalent",
        ],
    }
    with respx.mock(assert_all_called=False) as router:
        routes = _mock_proofcv(router, resume=resume)
        assert _draft(tmp_path) == EXIT_OK
    assert not routes["suggest"].called


def test_first_skill_gap_prefers_the_jobs_listed_skills():
    gaps = [
        {"skill": "Agile mindset", "reason": "x"},
        {"skill": "kafka", "reason": "x"},
    ]
    assert first_skill_gap(gaps) == "Agile mindset"
    assert first_skill_gap(gaps, ["Go", "Kafka"]) == "kafka"


def test_suggestion_status_is_recorded_as_returned(env, tmp_path, capsys):
    with respx.mock(assert_all_called=False) as router:
        routes = _mock_proofcv(router)
        routes["suggest"].mock(return_value=httpx.Response(202, json={"id": "sg_56"}))
        assert _draft(tmp_path) == EXIT_OK
    record = json.loads((tmp_path / JOB_ID / "application.json").read_text())
    assert record["suggestion"]["status"] is None
    assert "not 'pending'" in capsys.readouterr().err


def test_suggestion_failure_still_writes_the_record(env, tmp_path, capsys):
    with respx.mock(assert_all_called=False) as router:
        routes = _mock_proofcv(router)
        routes["suggest"].mock(
            return_value=httpx.Response(
                403, json={"error": "insufficient_scope", "required": "suggestions:write"}
            )
        )
        assert _draft(tmp_path) == EXIT_SUGGESTION_FAILED
    record = json.loads((tmp_path / JOB_ID / "application.json").read_text())
    assert record["resume_id"] == "rs_9001"
    assert record["suggestion"]["http_status"] == 403
    assert "suggestions:write" in record["suggestion"]["error"]
    assert record["suggestion_id"] is None
    assert "suggestions:write" in capsys.readouterr().err


def test_failure_after_resume_creation_names_the_resume_on_stderr(env, tmp_path, capsys):
    with respx.mock(assert_all_called=False) as router:
        routes = _mock_proofcv(router)
        routes["facts"].mock(return_value=httpx.Response(500, json={"error": "boom"}))
        assert _draft(tmp_path) == EXIT_ERROR
    err = capsys.readouterr().err
    assert "Resume rs_9001 was created" in err
    assert not (tmp_path / JOB_ID).exists()


def test_rerun_refuses_to_overwrite_then_archives_with_force(env, tmp_path):
    with respx.mock(assert_all_called=False) as router:
        routes = _mock_proofcv(router)
        assert _draft(tmp_path) == EXIT_OK
        first = json.loads((tmp_path / JOB_ID / "application.json").read_text())

        assert _draft(tmp_path) == EXIT_CONFIG
        assert routes["create"].call_count == 1  # no quota spent on a refused rerun

        assert _draft(tmp_path, "--force") == EXIT_OK
    job_dir = tmp_path / JOB_ID
    history = list((job_dir / "history").iterdir())
    assert len(history) == 1
    assert json.loads((history[0] / "application.json").read_text()) == first
    assert (history[0] / "resume.pdf").exists()
    second = json.loads((job_dir / "application.json").read_text())
    assert second["previous_draft"] == str(history[0])


def test_rate_limit_is_retried_after_retry_after(env, tmp_path, monkeypatch):
    waits: list[float] = []
    monkeypatch.setattr("applypilot.client.time.sleep", waits.append)
    with respx.mock(assert_all_called=False) as router:
        routes = _mock_proofcv(router)
        routes["facts"].mock(
            side_effect=[
                httpx.Response(429, headers={"Retry-After": "2"}, json={"error": "rate_limited"}),
                httpx.Response(200, json={"facts": FACTS}),
            ]
        )
        assert _draft(tmp_path) == EXIT_OK
    assert waits == [2.0]


def test_daily_quota_429_stops_at_once(env, tmp_path, monkeypatch, capsys):
    waits: list[float] = []
    monkeypatch.setattr("applypilot.client.time.sleep", waits.append)
    with respx.mock(assert_all_called=False) as router:
        routes = _mock_proofcv(router)
        routes["create"].mock(
            return_value=httpx.Response(
                429, headers={"Retry-After": "18000"}, json={"error": "rate_limited"}
            )
        )
        assert _draft(tmp_path) == EXIT_ERROR
    assert waits == []
    assert routes["create"].call_count == 1
    err = capsys.readouterr().err
    assert "daily resume quota" in err and "18000" in err


@pytest.mark.parametrize(
    "body",
    [
        {"error": "insufficient_scope", "required": "resumes:write"},
        {"detail": {"error": "insufficient_scope", "required": "resumes:write"}},
    ],
)
def test_missing_scope_is_reported(env, tmp_path, capsys, body):
    with respx.mock(assert_all_called=False) as router:
        routes = _mock_proofcv(router)
        routes["create"].mock(return_value=httpx.Response(403, json=body))
        assert _draft(tmp_path) == EXIT_ERROR
    err = capsys.readouterr().err
    assert "resumes:write" in err
    assert MAIN_KEY not in err


def test_unsafe_resume_id_is_not_put_in_a_url(env, tmp_path, capsys):
    with respx.mock(assert_all_called=False) as router:
        routes = _mock_proofcv(router)
        routes["create"].mock(
            return_value=httpx.Response(201, json={**RESUME, "id": "../../answers"})
        )
        assert _draft(tmp_path) == EXIT_ERROR
    assert not routes["answers"].called and not routes["pdf"].called
    assert "unexpected resume id" in capsys.readouterr().err


def test_facts_pagination_is_followed(env, tmp_path):
    with respx.mock(assert_all_called=False) as router:
        routes = _mock_proofcv(router)
        routes["facts"].mock(
            side_effect=[
                httpx.Response(200, json={"data": FACTS[:1], "next_cursor": "c2"}),
                httpx.Response(200, json={"data": FACTS[1:], "next_cursor": None}),
            ]
        )
        assert _draft(tmp_path) == EXIT_OK
    assert routes["facts"].calls[1].request.url.params["cursor"] == "c2"
    record = json.loads((tmp_path / JOB_ID / "application.json").read_text())
    assert record["fact_ids_cited"] == ["f_101", "f_102", "f_103"]


@pytest.mark.parametrize("missing", ["PROOFCV_BASE_URL", "PROOFCV_API_KEY"])
def test_missing_config_exits_with_config_error(env, tmp_path, missing):
    env.delenv(missing)
    assert _draft(tmp_path) == EXIT_CONFIG


@pytest.mark.parametrize(
    ("url", "ok"),
    [
        ("http://localhost:8000", True),
        ("http://127.0.0.1:8000/api/v1", True),
        ("https://proofcv.example", True),
        ("http://proofcv.example", False),
        ("ftp://proofcv.example", False),
    ],
)
def test_plain_http_only_for_localhost(url, ok):
    env = {"PROOFCV_BASE_URL": url, "PROOFCV_API_KEY": "k"}
    if ok:
        assert Settings.from_env(env).base_url == url
    else:
        with pytest.raises(ConfigError):
            Settings.from_env(env)


@pytest.mark.parametrize("job_id", ["../etc", "jp_demo_101", "jp_Upper", "jp_trailing-"])
def test_job_id_must_match_the_contract_pattern(env, tmp_path, job_id):
    assert main(["draft", "--job-id", job_id, "--audience", "mnc", "--out-dir", str(tmp_path)]) == 2


def test_default_out_dir_is_inside_the_stub_not_the_cwd():
    assert DEFAULT_OUT_DIR.name == "drafts"
    assert (DEFAULT_OUT_DIR.parent / "pyproject.toml").exists()
    assert "drafts/" in (DEFAULT_OUT_DIR.parent / ".gitignore").read_text()
