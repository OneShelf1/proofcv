"""Merge the same real-world fact found in several sources into one fact.

Two facts merge when they have the same type, the same normalised identity and overlapping
dates (an unknown date overlaps anything):

- role, certification: organisation (legal suffixes and city ignored) + title
- education: organisation + title + the grade values it states, so a degree fact never
  swallows a "CGPA 8.4 (till 6th sem)" grade fact, and two different grades stay apart
- skill: the skill name, ignoring case, spacing and punctuation
- project: title (or text when there is no title)
- bullet, award, language: organisation + text

The merged fact keeps the first fact's id, text and quote, fills empty fields from the others,
and keeps **every** evidence line, so it lists all its sources. Its metrics stay backed by its
own quote: two facts whose metrics differ are never merged. Skills are unioned; each one is
backed by the quote or the source record of one of the evidence lines.

Disagreements are never silently resolved: the first fact's dates stay, and
:func:`merge_duplicates_with_notes` returns a note per conflict for the candidate to resolve.
Notes are kept out of ``evidence``, whose lines are always ``<source>[ (<where>)]: <quote>``.
"""

from __future__ import annotations

from app.importers.text import collapse, norm, norm_org, skill_key


def _metric_values(fact: dict) -> tuple[float, ...]:
    values = []
    for m in fact.get("metrics") or []:
        value = m.get("value") if isinstance(m, dict) else None
        if isinstance(value, int | float) and not isinstance(value, bool):
            values.append(round(float(value), 6))
    return tuple(sorted(set(values)))


def _key(fact: dict) -> tuple | None:
    ftype = fact.get("type")
    org = norm_org(fact.get("organization"))
    title = norm(fact.get("title"))
    text = norm(fact.get("text"))
    if ftype in ("role", "certification"):
        if not title:
            return None  # a dates-only line is too thin to merge safely
        return (ftype, org, title)
    if ftype == "education":
        if not title:
            return None
        return (ftype, org, title, _metric_values(fact))
    if ftype == "skill":
        k = skill_key(fact.get("text") or "")
        return (ftype, k) if k else None
    if ftype == "project":
        return (ftype, title or text) if (title or text) else None
    if not text:
        return None
    return (ftype, org, text)


def _overlaps(a: dict, b: dict) -> bool:
    a_start, a_end = a.get("start_date"), a.get("end_date")
    b_start, b_end = b.get("start_date"), b.get("end_date")
    if not (a_start or a_end) or not (b_start or b_end):
        return True
    lo_a, hi_a = a_start or a_end, a_end or "9999-12"
    lo_b, hi_b = b_start or b_end, b_end or "9999-12"
    return lo_a <= hi_b and lo_b <= hi_a


def _can_merge(base: dict, other: dict) -> bool:
    """Same metrics (or the other states none): the merged fact's quote must back them all."""
    other_values = _metric_values(other)
    return not other_values or other_values == _metric_values(base)


def _label(fact: dict) -> str:
    text = collapse(str(fact.get("text") or ""))
    return text if len(text) <= 60 else text[:57] + "..."


def _merge_into(base: dict, other: dict, notes: list[str]) -> None:
    for field in ("organization", "title", "start_date", "end_date"):
        if not base.get(field) and other.get(field):
            base[field] = other[field]
    for field in ("start_date", "end_date"):
        if base.get(field) and other.get(field) and base[field] != other[field]:
            note = (
                f'Sources disagree on the {field.replace("_", " ")} of "{_label(base)}": '
                f"{base[field]} vs {other[field]}. Kept {base[field]}; check it when you verify."
            )
            if note not in notes:
                notes.append(note)
    skills = list(base.get("skills") or [])
    seen = {skill_key(s) for s in skills}
    for s in other.get("skills") or []:
        if skill_key(s) not in seen:
            skills.append(s)
            seen.add(skill_key(s))
    base["skills"] = skills
    lines = [ln for ln in (base.get("evidence") or "").splitlines() if ln]
    for line in (other.get("evidence") or "").splitlines():
        if line and line not in lines:
            lines.append(line)
    base["evidence"] = "\n".join(lines) or None
    conf = [
        c for c in (base.get("confidence"), other.get("confidence")) if isinstance(c, int | float)
    ]
    base["confidence"] = max(conf) if conf else None
    # A merged fact is only as confirmed as its least-confirmed part.
    sa, sb = base.get("status", "unverified"), other.get("status", "unverified")
    if sa != sb:
        base["status"] = "unverified"
        if "verified_at" in base:
            base["verified_at"] = None
    if base.get("visibility") != other.get("visibility") and "private" in (
        base.get("visibility"),
        other.get("visibility"),
    ):
        base["visibility"] = "private"


def merge_duplicates_with_notes(facts: list[dict]) -> tuple[list[dict], list[str]]:
    """(one fact per distinct claim, notes on conflicts the candidate should resolve).

    Input order is kept; the input is not mutated.
    """
    out: list[dict] = []
    keys: list[tuple | None] = []
    notes: list[str] = []
    for fact in facts:
        k = _key(fact)
        target = None
        if k is not None:
            for i, existing in enumerate(out):
                if keys[i] == k and _overlaps(existing, fact) and _can_merge(existing, fact):
                    target = existing
                    break
        if target is None:
            copy = dict(fact)
            copy["skills"] = list(fact.get("skills") or [])
            copy["metrics"] = [dict(m) for m in fact.get("metrics") or []]
            out.append(copy)
            keys.append(k)
        else:
            _merge_into(target, fact, notes)
    return out, notes


def merge_duplicates(facts: list[dict]) -> list[dict]:
    """One fact per distinct claim, keeping all evidence. Input order is kept; input not mutated.

    Use :func:`merge_duplicates_with_notes` to also get the conflicts found while merging.
    """
    return merge_duplicates_with_notes(facts)[0]
