#!/usr/bin/env python3
"""Score the importers against the fixture answer keys.

Runs every importer for a fictional candidate (old resume PDF, DOCX if present, LinkedIn export,
GitHub mocks, braindump) with the configured AI provider and compares the facts with
``fixtures/candidates/<slug>/expected/ground_truth.json``.

Usage (from the repo root or backend/):

    cd backend && uv run python ../evals/import_score.py                 # all candidates
    cd backend && uv run python ../evals/import_score.py dev4y_rahul --json
    cd backend && AI_PROVIDER=none uv run python ../evals/import_score.py

GitHub is always served from the fixture's mocked JSON (never the real API). The AI provider is
``get_provider()`` (``AI_PROVIDER``); with ``none`` the PDF/DOCX/braindump sources score zero
found and zero invented.

Exit code: 0 when no source has an invented fact, a bad quote or a bad metric; 1 otherwise;
2 for bad usage. Missed facts are reported but never fail the run (recall depends on the model).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND = REPO_ROOT / "backend"
CANDIDATES_DIR = REPO_ROOT / "fixtures" / "candidates"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import httpx  # noqa: E402

from app.domain import ContactInfo  # noqa: E402
from app.importers import (  # noqa: E402
    import_braindump,
    import_github,
    import_linkedin_zip,
    import_resume_docx,
    import_resume_pdf,
)
from app.importers.private import is_biodata_fact, is_private_fact  # noqa: E402
from app.importers.scoring import score_contact, score_source  # noqa: E402

PRIVATE_KEYS = ("notice_period_days", "current_ctc_lpa", "expected_ctc_lpa", "relocation",
                "preferred_cities")


def load_provider(name: str | None):
    from app.ai import get_provider
    from app.config import Settings, get_settings

    settings = Settings(ai_provider=name) if name else get_settings()
    return get_provider(settings)


def mock_github(cdir: Path) -> tuple[str, httpx.Client]:
    user = (cdir / "inputs/github/user.json").read_bytes()
    repos = (cdir / "inputs/github/repos.json").read_bytes()
    login = json.loads(user)["login"]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == f"/users/{login}":
            return httpx.Response(200, content=user, headers={"content-type": "application/json"})
        if request.url.path == f"/users/{login}/repos":
            return httpx.Response(200, content=repos, headers={"content-type": "application/json"})
        return httpx.Response(404, json={"message": "Not Found"})

    return login, httpx.Client(transport=httpx.MockTransport(handler))


def stored_contact(gt: dict) -> ContactInfo:
    """The candidate's saved contact, as the API passes it to the brain-dump importer."""
    c = gt["contact"]
    links = tuple(x for x in (c.get("linkedin"), c.get("github")) if x)
    return ContactInfo(name=c.get("name"), email=c.get("email"), phone=c.get("phone"),
                       city=c.get("city"), links=links)


def run_candidate(cdir: Path, provider) -> dict:
    gt = json.loads((cdir / "expected/ground_truth.json").read_text(encoding="utf-8"))
    results = {}
    results["pdf"] = import_resume_pdf((cdir / "inputs/old_resume.pdf").read_bytes(), provider)
    if (cdir / "inputs/old_resume.docx").is_file():
        docx_bytes = (cdir / "inputs/old_resume.docx").read_bytes()
        results["docx"] = import_resume_docx(docx_bytes, provider)
    results["linkedin"] = import_linkedin_zip((cdir / "inputs/linkedin_export.zip").read_bytes())
    login, client = mock_github(cdir)
    with client:
        results["github"] = import_github(login, client=client)
    # Notes have no name header: the API passes the stored contact so the name is removed
    # (without it the importer sends nothing to the AI). Resumes are imported without it, so
    # the eval also checks that code finds the contact block on its own.
    results["braindump"] = import_braindump(
        (cdir / "inputs/braindump.txt").read_text(encoding="utf-8"), provider,
        contact=stored_contact(gt),
    )

    sources = {}
    for kind, result in results.items():
        score = score_source(kind, result.facts, gt["facts"], result.source_text)
        sources[kind] = score.as_dict()
        sources[kind]["warnings"] = len(result.warnings)

    contact = {}
    for kind in ("pdf", "docx", "github"):
        if kind in results:
            contact[kind] = score_contact(results[kind].contact, gt["contact"])

    got = results["braindump"].private_answers or {}
    expected = gt["private_answers"]
    private = {k: got.get(k) == expected.get(k) for k in PRIVATE_KEYS}

    # Private answers and biodata must never come back as facts from any source.
    leaked = [
        f["text"] for r in results.values() for f in r.facts
        if is_private_fact(f) or is_biodata_fact(f)
    ]
    return {"candidate": cdir.name, "sources": sources, "contact": contact,
            "private_answers": private, "private_leaked_as_facts": leaked}


def failed(report: dict) -> bool:
    return bool(report["private_leaked_as_facts"]) or any(
        s["invented"] or s["bad_quote"] or s["bad_metric"] for s in report["sources"].values()
    )


def render(report: dict) -> str:
    lines = [f"== {report['candidate']}"]
    lines.append(f"  {'source':<10} {'expected':>8} {'found':>6} {'missed':>6} {'invented':>8} "
                 f"{'bad_quote':>9} {'bad_metric':>10}")
    for kind, s in report["sources"].items():
        lines.append(f"  {kind:<10} {s['expected']:>8} {s['found']:>6} {s['missed']:>6} "
                     f"{s['invented']:>8} {s['bad_quote']:>9} {s['bad_metric']:>10}")
        for fact in s["invented_facts"]:
            lines.append(f"      INVENTED ({fact['type']}): {fact['text']}")
    for kind, fields in report["contact"].items():
        ok = [k for k, v in fields.items() if v]
        lines.append(f"  contact from {kind}: {', '.join(ok) or 'none'}")
    ok = [k for k, v in report["private_answers"].items() if v]
    bad = [k for k, v in report["private_answers"].items() if not v]
    lines.append(f"  private answers match: {', '.join(ok) or 'none'}"
                 + (f"; differ: {', '.join(bad)}" if bad else ""))
    if report["private_leaked_as_facts"]:
        lines.append(f"  PRIVATE ANSWER LEAKED AS A FACT: {len(report['private_leaked_as_facts'])}")
    lines.append(f"  => {'FAIL' if failed(report) else 'PASS'}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Score importers against fixture answer keys.")
    ap.add_argument("slugs", nargs="*", help="candidate slugs (default: all)")
    ap.add_argument("--provider", choices=["claude", "ollama", "none"],
                    help="override AI_PROVIDER for this run")
    ap.add_argument("--json", action="store_true", help="print one JSON report instead of tables")
    args = ap.parse_args(argv)

    if args.slugs:
        dirs = [CANDIDATES_DIR / s for s in args.slugs]
        missing = [d.name for d in dirs if not (d / "expected/ground_truth.json").is_file()]
        if missing:
            print(f"unknown candidate(s): {', '.join(missing)}", file=sys.stderr)
            return 2
    else:
        dirs = sorted(d for d in CANDIDATES_DIR.iterdir()
                      if (d / "expected/ground_truth.json").is_file())

    provider = load_provider(args.provider)
    reports = [run_candidate(d, provider) for d in dirs]
    if args.json:
        print(json.dumps({"provider": provider.name, "reports": reports}, indent=2))
    else:
        print(f"provider: {provider.name}")
        for report in reports:
            print(render(report))
    return 1 if any(failed(r) for r in reports) else 0


if __name__ == "__main__":
    sys.exit(main())
