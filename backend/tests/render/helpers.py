"""Build contract-shaped Resume dicts from the fictional fixtures' ground-truth facts.

Each resume below is what tailoring with AI_PROVIDER=none would store: every line is the
verbatim text of a verified fact and cites it (plus its role/project/education fact, so the
template can print the header from the database). Contact details come from the fixture's
``contact`` block, as ContactInfo, and never from fact text.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.domain import ContactInfo

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = REPO_ROOT / "fixtures" / "candidates"


def load_ground_truth(slug: str) -> dict[str, Any]:
    return json.loads((FIXTURES / slug / "expected" / "ground_truth.json").read_text("utf-8"))


def verified_facts(slug: str) -> dict[str, dict[str, Any]]:
    """Every ground-truth fact as a verified, resume-visible fact dict (test data only)."""
    facts = {}
    for raw in load_ground_truth(slug)["facts"]:
        fact = {k: v for k, v in raw.items() if k not in ("source_file", "source_quote")}
        fact.update(status="verified", visibility="resume", evidence=raw.get("source_quote"))
        facts[fact["id"]] = fact
    return facts


def contact_info(slug: str) -> ContactInfo:
    contact = load_ground_truth(slug)["contact"]
    return ContactInfo(
        name=contact["name"],
        email=contact["email"],
        phone=contact["phone"],
        city=contact["city"],
        links=tuple(link for link in (contact.get("linkedin"), contact.get("github")) if link),
    )


# (section name, [line, ...]); a line is a tuple of short fact ids ("f22"); its text is the
# first fact's text. Skills lines are (label, [skill ids]) and print "label: names".
SPECS: dict[str, list[tuple[str, list[Any]]]] = {
    "fresher_ananya": [
        ("Education", [("f04",), ("f05",), ("f06",)]),
        (
            "Skills",
            [
                ("Languages", ["f07", "f08", "f09", "f10"]),
                ("Web", ["f11", "f12", "f13", "f14", "f15", "f16"]),
                ("Databases and tools", ["f17", "f18", "f19", "f62", "f63", "f20"]),
            ],
        ),
        ("Projects", [("f29", "f28"), ("f34", "f32"), ("f37", "f35")]),
        ("Internships", [("f22",), ("f25", "f22"), ("f26", "f22"), ("f77", "f22"), ("f78", "f22")]),
        ("Certifications", [("f38",)]),
        ("Achievements", [("f30",), ("f39",), ("f40",)]),
        ("Positions of Responsibility", [("f50",), ("f90", "f50"), ("f91", "f50")]),
    ],
    "dev4y_rahul": [
        (
            "Skills",
            [
                ("Languages", ["f13", "f15", "f14"]),
                ("Frameworks", ["f16", "f17", "f18", "f60", "f61"]),
                ("Data and messaging", ["f54", "f19", "f53", "f52"]),
                ("Tools", ["f21", "f22", "f23", "f56", "f24"]),
            ],
        ),
        (
            "Experience",
            [
                ("f37",),
                ("f96", "f37"),
                ("f97", "f37"),
                ("f98", "f37"),
                ("f99", "f37"),
                ("f100", "f37"),
                ("f102", "f37"),
                ("f109", "f44"),
                ("f110", "f44"),
                ("f113", "f44"),
                ("f115", "f01"),
            ],
        ),
        ("Projects", [("f86",), ("f88",), ("f87",)]),
        ("Education", [("f26",), ("f27",)]),
        ("Certifications", [("f89",), ("f90",)]),
        ("Achievements", [("f114",)]),
    ],
    "gcc_manager_meera": [
        (
            "Skills",
            [
                ("Languages and frameworks", ["f05", "f06", "f10", "f11", "f24"]),
                ("Data and messaging", ["f12", "f14", "f15", "f16"]),
                ("Cloud and tools", ["f22", "f17", "f18", "f20", "f21"]),
                ("Management", ["f75", "f78", "f23"]),
            ],
        ),
        (
            "Experience",
            [
                ("f54",),
                ("f88", "f54"),
                ("f91", "f54"),
                ("f92", "f54"),
                ("f98", "f54"),
                ("f96", "f54"),
                ("f100", "f54"),
                ("f104", "f54"),
                ("f107", "f57"),
                ("f108", "f57"),
                ("f110", "f57"),
                ("f114", "f59"),
                ("f60", "f59"),
                ("f62", "f61"),
                ("f40", "f61"),
            ],
        ),
        ("Projects", [("f80",), ("f81",)]),
        ("Certifications", [("f83",), ("f84",)]),
        ("Education", [("f45",), ("f46",)]),
        ("Achievements", [("f95",), ("f90",), ("f115",)]),
    ],
}


def build_resume(slug: str, *, template: str, audience: str) -> tuple[dict, dict]:
    """A contract Resume dict for the fixture, and facts_by_id."""
    facts = verified_facts(slug)

    def fid(short: str) -> str:
        return f"{slug}-{short}"

    sections = []
    for name, lines in SPECS[slug]:
        bullets = []
        for line in lines:
            if name == "Skills":
                label, ids = line
                names = ", ".join(facts[fid(i)]["text"] for i in ids)
                bullets.append({"text": f"{label}: {names}", "fact_ids": [fid(i) for i in ids]})
            else:
                ids = [fid(i) for i in line]
                bullets.append({"text": facts[ids[0]]["text"], "fact_ids": ids})
        sections.append({"name": name, "bullets": bullets})
    resume = {
        "id": f"res_{slug.replace('_', '')}",
        "profile_version": 1,
        "job_ref": None,
        "audience": audience,
        "template": template,
        "sections": sections,
        "summary": None,
        "honesty_report": None,
        "keyword_coverage": {"covered": [], "missing": []},
        "gaps": [],
        "page_count": 1,
        "created_at": "2026-12-17T00:00:00Z",
    }
    return resume, facts
