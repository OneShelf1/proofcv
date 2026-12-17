"""GitHub import through the REST API shape, served by a mock transport (never the network)."""

from __future__ import annotations

import httpx
import pytest
import respx

from app.config import get_settings
from app.importers import ImportFailed, import_github
from app.importers.scoring import score_source
from tests.importers.conftest import CANDIDATES, github_client, ground_truth

LOGINS = {
    "dev4y_rahul": "rahulmenon-fixture",
    "fresher_ananya": "ananyak-fixture",
    "gcc_manager_meera": "meera-iyer-fixture",
}


@pytest.mark.parametrize("slug", CANDIDATES)
def test_github_import_matches_ground_truth(slug, no_network):
    gt = ground_truth(slug)
    result = import_github(LOGINS[slug], client=github_client(slug))
    score = score_source("github", result.facts, gt["facts"], result.source_text)
    assert score.missed == [], score.missed
    assert score.invented == [], [f["text"] for f in score.invented]
    assert score.bad_quote == []
    assert all(f["status"] == "unverified" for f in result.facts)
    # The profile link is contact data: it goes to the contact record, not to a fact.
    assert gt["contact"]["github"] in result.contact.links
    assert all(f["type"] != "link" for f in result.facts)
    assert LOGINS[slug] not in result.source_text
    assert all(LOGINS[slug] not in (f["evidence"] or "") for f in result.facts)


@pytest.mark.parametrize(
    "slug,fork",
    [
        ("dev4y_rahul", "awesome-java-notes"),
        ("fresher_ananya", "interview-prep-handbook"),
        ("gcc_manager_meera", "awesome-engineering-leadership"),
    ],
)
def test_forks_are_skipped(slug, fork, no_network):
    result = import_github(LOGINS[slug], client=github_client(slug))
    assert all(f["title"] != fork for f in result.facts)
    assert any(fork in w for w in result.warnings)


def test_empty_repo_is_skipped_and_stars_are_not_achievements(no_network):
    result = import_github("ananyak-fixture", client=github_client("fresher_ananya"))
    assert "hello-world" not in {f["title"] for f in result.facts}
    assert all("star" not in f["text"].lower() for f in result.facts)
    # "code, chai, repeat" is not a career claim.
    assert all(not f["text"].startswith("GitHub bio") for f in result.facts)


def test_repo_language_is_the_skill_and_dates_come_from_the_api(no_network):
    result = import_github("rahulmenon-fixture", client=github_client("dev4y_rahul"))
    repo = next(f for f in result.facts if f["title"] == "settlement-file-parsers")
    assert repo["type"] == "project"
    assert (
        repo["source_quote"]
        == "Python scripts to parse sample bank settlement CSVs (dummy data only)"
    )
    assert repo["skills"][0] == "Python"
    assert (repo["start_date"], repo["end_date"]) == ("2024-05", "2024-07")


def test_calls_only_the_two_public_endpoints(no_network):
    calls: list[str] = []
    import_github(
        "https://github.com/rahulmenon-fixture", client=github_client("dev4y_rahul", calls)
    )
    base = get_settings().github_api_base.rstrip("/")
    assert calls == [
        f"{base}/users/rahulmenon-fixture",
        f"{base}/users/rahulmenon-fixture/repos?per_page=100",
    ]


@respx.mock
def test_works_with_respx_and_default_client():
    base = get_settings().github_api_base.rstrip("/")
    respx.get(f"{base}/users/someone-fixture").mock(
        return_value=httpx.Response(
            200,
            json={
                "login": "someone-fixture",
                "html_url": "https://github.com/someone-fixture",
                "bio": None,
            },
        )
    )
    respx.get(f"{base}/users/someone-fixture/repos").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "name": "tiny-cli",
                    "description": "A tiny CLI in Go",
                    "language": "Go",
                    "fork": False,
                    "size": 12,
                    "created_at": "2023-01-02T00:00:00Z",
                    "pushed_at": "2023-02-03T00:00:00Z",
                    "topics": [],
                }
            ],
        )
    )
    result = import_github("someone-fixture")
    assert [f["text"] for f in result.facts] == ["tiny-cli: A tiny CLI in Go"]


@pytest.mark.parametrize("status", [404, 403, 500])
def test_api_errors_raise_import_failed(status, no_network):
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(status, json={})))
    with pytest.raises(ImportFailed):
        import_github("someone-fixture", client=client)


@pytest.mark.parametrize("bad", ["", "../etc", "a b", "-lead", "x" * 40, "user/../../x"])
def test_invalid_usernames_are_rejected_before_any_request(bad, no_network):
    with pytest.raises(ImportFailed):
        import_github(
            bad,
            client=httpx.Client(
                transport=httpx.MockTransport(lambda r: pytest.fail("no request expected"))
            ),
        )


def _serve(user: dict, repos: list[dict], status: int = 200) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/repos"):
            return httpx.Response(status, json=repos)
        return httpx.Response(status, json=user)

    return httpx.Client(transport=httpx.MockTransport(handler))


def _repo(name: str, desc: str, **extra) -> dict:
    return {
        "name": name,
        "description": desc,
        "language": "Python",
        "fork": False,
        "size": 10,
        "created_at": "2023-01-02T00:00:00Z",
        "pushed_at": "2023-02-03T00:00:00Z",
        "topics": [],
        **extra,
    }


USER = {"login": "kavya-dev", "html_url": "https://github.com/kavya-dev", "bio": None}


def test_digits_in_a_repo_name_do_not_drop_the_project(no_network):
    repos = [
        _repo("covid19-tracker", "Dashboard of district case counts"),
        _repo("web3-wallet", "A toy wallet UI"),
    ]
    result = import_github("kavya-dev", client=_serve(USER, repos))
    assert [f["title"] for f in result.facts] == ["covid19-tracker", "web3-wallet"]


def test_numbers_in_a_description_still_need_the_description(no_network):
    # The repo name backs its own digits only, never a number in the claim.
    repos = [_repo("tracker-2", "Tracks 2 metrics")]
    result = import_github("kavya-dev", client=_serve(USER, repos))
    assert [f["source_quote"] for f in result.facts] == ["Tracks 2 metrics"]


def test_profile_readme_and_personal_site_repos_are_not_projects(no_network):
    repos = [
        _repo("kavya-dev", "Config files for my GitHub profile."),
        _repo("kavya-dev.github.io", "My personal site"),
        _repo("ledger", "Toy ledger in Flask"),
    ]
    result = import_github("kavya-dev", client=_serve(USER, repos))
    assert [f["title"] for f in result.facts] == ["ledger"]
    assert "https://kavya-dev.github.io" in result.contact.links
    assert all("kavya-dev" not in f["text"] for f in result.facts)


def test_a_repo_text_holding_the_username_is_dropped(no_network):
    repos = [_repo("notes", "Notes by kavya-dev on Flask")]
    result = import_github("kavya-dev", client=_serve(USER, repos))
    assert result.facts == []
    assert any("contact details" in w for w in result.warnings)


@pytest.mark.parametrize("status", [301, 302, 307])
def test_redirect_for_a_renamed_user_is_an_error(status, no_network):
    with pytest.raises(ImportFailed, match="moved or was renamed"):
        import_github("kavya-dev", client=_serve(USER, [], status=status))


def test_a_full_page_of_repos_warns_that_more_may_exist(no_network):
    repos = [_repo(f"repo-{i}", f"Small Flask experiment number {i}") for i in range(100)]
    result = import_github("kavya-dev", client=_serve(USER, repos))
    assert any("first 100 public repos" in w for w in result.warnings)
