"""GitHub importer: the candidate's own public profile through the REST API. Code only, no AI.

Calls ``GET {github_api_base}/users/{username}`` and ``GET .../users/{username}/repos?per_page=100``
(no login, no scraping). Forks and empty repos are skipped; every other repo with a description
becomes a project fact quoting that description, with the repo's language as its skill. The
profile URL, name, email and location are contact details and go to ``ImportResult.contact``.
"""

from __future__ import annotations

import re

import httpx

from app.ai.redact import redact_contacts
from app.config import get_settings
from app.domain import ContactInfo
from app.importers.base import FactChecker, ImportFailed, ImportResult
from app.importers.private import find_cities
from app.importers.text import find_skills, iso_to_month, topic_skill

USERNAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}$")
_PROFILE_URL_RE = re.compile(r"(?i)^(?:https?://)?(?:www\.)?github\.com/([^/?#\s]+)/?$")
_CAREER_WORD_RE = re.compile(
    r"(?i)\b(?:engineer\w*|developer|dev|manager|lead|architect|analyst|scientist|student|intern|"
    r"designer|consultant|programmer|researcher|founder|sre|devops)\b"
)
TIMEOUT = httpx.Timeout(10.0)
PER_PAGE = 100


def normalise_username(value: str) -> str:
    """A GitHub username from ``user``, ``@user`` or a github.com profile URL."""
    value = (value or "").strip()
    m = _PROFILE_URL_RE.match(value)
    if m:
        value = m.group(1)
    value = value.lstrip("@")
    if not USERNAME_RE.match(value):
        raise ImportFailed("That is not a valid GitHub username.")
    return value


def _get_json(client: httpx.Client, url: str, params: dict | None = None) -> object:
    try:
        resp = client.get(url, params=params, headers={"Accept": "application/vnd.github+json"})
    except httpx.HTTPError as exc:
        raise ImportFailed("GitHub could not be reached. Try again later.") from exc
    if 300 <= resp.status_code < 400:
        # A renamed or moved account answers with a redirect; never follow it as if it were
        # the user that was asked for.
        raise ImportFailed(
            "GitHub says this account has moved or was renamed. Enter the current username."
        )
    if resp.status_code == 404:
        raise ImportFailed("No public GitHub user with that username.")
    if resp.status_code in (403, 429):
        raise ImportFailed("GitHub's rate limit was reached. Try again in an hour.")
    if resp.status_code >= 400:
        raise ImportFailed(f"GitHub answered with an error ({resp.status_code}).")
    try:
        return resp.json()
    except ValueError as exc:
        raise ImportFailed("GitHub sent a response that is not JSON.") from exc


def _contact(user: dict) -> ContactInfo | None:
    links = []
    for key in ("html_url", "blog"):
        value = user.get(key)
        if isinstance(value, str) and value.strip():
            url = value.strip()
            links.append(url if "://" in url else f"https://{url}")
    location = user.get("location") if isinstance(user.get("location"), str) else None
    city = None
    if location:
        cities = find_cities(location)
        city = cities[0] if cities else location.split(",")[0].strip() or None
    name = user.get("name") if isinstance(user.get("name"), str) and user["name"].strip() else None
    email = (
        user.get("email") if isinstance(user.get("email"), str) and user["email"].strip() else None
    )
    if not any((links, city, name, email)):
        return None
    return ContactInfo(name=name, email=email, city=city, links=tuple(links))


def import_github(username: str, client: httpx.Client | None = None) -> ImportResult:
    """Import public repos of the candidate's own GitHub account. Pure function, no AI, no DB."""
    login = normalise_username(username)
    base = get_settings().github_api_base.rstrip("/")
    own_client = client is None
    http = client or httpx.Client(timeout=TIMEOUT, follow_redirects=False)
    try:
        user = _get_json(http, f"{base}/users/{login}")
        repos = _get_json(http, f"{base}/users/{login}/repos", {"per_page": PER_PAGE})
    finally:
        if own_client:
            http.close()
    if not isinstance(user, dict) or not isinstance(repos, list):
        raise ImportFailed("GitHub sent an unexpected response.")

    contact = _contact(user)
    warnings: list[str] = []
    if len(repos) >= PER_PAGE:
        warnings.append(
            f"Only the first {PER_PAGE} public repos were read. Add other projects by form."
        )
    own_site = f"{login.lower()}.github.io"
    proposals: list[dict] = []
    lines: list[str] = []

    bio = user.get("bio") if isinstance(user.get("bio"), str) else ""
    if bio.strip():
        lines.append(f"bio: {bio}")
        bio_skills = find_skills(bio)
        # A bio is a career claim only when it names a role or a tool ("code, chai, repeat" is not).
        if bio_skills or _CAREER_WORD_RE.search(bio):
            proposals.append(
                {
                    "type": "bullet",
                    "text": f"GitHub bio: {bio.strip()}",
                    "organization": None,
                    "title": None,
                    "start_date": None,
                    "end_date": None,
                    "metrics": [],
                    "skills": bio_skills,
                    "source_quote": bio.strip(),
                    "confidence": 1.0,
                    "_where": "profile bio",
                    "_support": "GitHub profile bio",
                }
            )

    skipped_forks, skipped_empty = [], []
    profile_repos = []
    for repo in repos:
        if not isinstance(repo, dict) or not isinstance(repo.get("name"), str):
            continue
        name = repo["name"]
        # The profile-README repo (named after the user) is not a project, and
        # "<login>.github.io" is the candidate's site: a link, so contact data.
        if name.lower() == login.lower():
            profile_repos.append(name)
            continue
        if name.lower() == own_site:
            site = f"https://{own_site}"
            links = contact.links if contact else ()
            if site not in links:
                contact = ContactInfo(
                    name=contact.name if contact else None,
                    email=contact.email if contact else None,
                    phone=contact.phone if contact else None,
                    city=contact.city if contact else None,
                    links=(*links, site),
                )
            profile_repos.append(name)
            continue
        if repo.get("fork"):
            skipped_forks.append(name)
            continue
        desc = repo.get("description") if isinstance(repo.get("description"), str) else ""
        if repo.get("size") == 0 or not desc.strip():
            skipped_empty.append(name)
            continue
        language = repo.get("language") if isinstance(repo.get("language"), str) else None
        lines.append(f"repo {name}: {desc}" + (f" (language: {language})" if language else ""))
        skills: list[str] = []
        for s in [
            language,
            *[topic_skill(t) for t in repo.get("topics") or [] if isinstance(t, str)],
        ]:
            if s and s.lower() not in {x.lower() for x in skills}:
                skills.append(s)
        proposals.append(
            {
                "type": "project",
                "text": f"{name}: {desc.strip()}",
                "organization": None,
                "title": name,
                "start_date": iso_to_month(repo.get("created_at")),
                "end_date": iso_to_month(repo.get("pushed_at")),
                "metrics": [],
                "skills": skills,
                "source_quote": desc.strip(),
                "confidence": 1.0,
                "_where": f"repo {name}, description",
                # The repo's name, language, topics and dates are API fields: they back the
                # fact's title, skills and dates (and digits in the name, "covid19-tracker").
                "_support": "\n".join(
                    [
                        f"name: {name}",
                        f"language: {language or ''}",
                        "topics: "
                        + ", ".join(t for t in repo.get("topics") or [] if isinstance(t, str)),
                        "skills: " + ", ".join(skills),
                        f"created_at: {repo.get('created_at') or ''}",
                        f"pushed_at: {repo.get('pushed_at') or ''}",
                    ]
                ),
            }
        )
    if skipped_forks:
        warnings.append(
            f"Skipped {len(skipped_forks)} forked repo(s), which are not your own work: "
            + ", ".join(skipped_forks)
        )
    if profile_repos:
        warnings.append(
            f"Skipped {len(profile_repos)} profile repo(s) (profile README or personal site); "
            "a personal site is kept with your contact links."
        )
    if skipped_empty:
        warnings.append(
            f"Skipped {len(skipped_empty)} repo(s) that are empty or have no description: "
            + ", ".join(skipped_empty)
            + ". Add a description on GitHub or add them by form."
        )

    source_text = redact_contacts("\n".join(lines), contact)
    checker = FactChecker("github", source_text, contact)
    facts = checker.check_all(proposals, code=True)
    return ImportResult(
        kind="github",
        label="GitHub public repos",
        source_text=source_text,
        facts=facts,
        contact=contact,
        private_answers=checker.private_answers or None,
        warnings=warnings + checker.warnings,
    )
