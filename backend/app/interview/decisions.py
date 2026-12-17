"""Accepting and rejecting proposals, as pure functions over the session state.

The database layer (:mod:`app.interview.service`) loads the facts, calls these, and writes the
result. Keeping this pure lets the honesty rules be tested on fixture facts without a database.
"""

from __future__ import annotations

import copy
from datetime import date
from typing import Any

from app.ai.redact import redact_contacts
from app.domain import ContactInfo
from app.interview.checks import check_proposal, text_skills
from app.interview.engine import proposal_view, target_answers
from app.interview.errors import AlreadyDecided, FactNotFound, ProposalInvalid, ProposalNotFound


def interview_evidence(quote: str, on: date) -> str:
    """The evidence line of a fact the candidate stated in an interview."""
    return f'stated in interview on {on.isoformat()}: "{quote}"'


def replaced_evidence(previous: str | None, new_fact_id: str, on: date) -> str:
    note = f"replaced by fact {new_fact_id} (rewritten in interview on {on.isoformat()})"
    return f"{previous}\n{note}" if previous else note


def find_proposal(state: dict[str, Any], n: int) -> dict[str, Any]:
    if isinstance(n, bool) or not isinstance(n, int):
        raise ProposalNotFound("No such proposal in this interview.")
    for proposal in state.get("proposals", []):
        if proposal.get("n") == n:
            return proposal
    raise ProposalNotFound("No such proposal in this interview.")


def base_fact_id(proposal: dict[str, Any]) -> str:
    """The fact whose type/organization/title/dates the new fact copies."""
    return str(proposal.get("replaces_fact_id") or proposal["target_fact_id"])


def build_accepted_fact(
    state: dict[str, Any],
    n: int,
    facts_by_id: dict[str, dict[str, Any]],
    *,
    today: date,
    text: str | None = None,
    contact: ContactInfo | None = None,
) -> dict[str, Any]:
    """The new verified fact for proposal ``n`` (a fact dict without ``id``).

    ``text`` is the candidate's own wording (required in spirit for code-built proposals,
    optional otherwise); it goes through the same code checks as the proposal itself
    (inflation, units, private answers included). Raises ProposalNotFound, AlreadyDecided
    (also when the fact it rewrites is already rejected), FactNotFound or
    ProposalInvalid(reasons).
    """
    proposal = find_proposal(state, n)
    if proposal.get("status") != "pending":
        raise AlreadyDecided("This proposal was already decided.")
    target_id = str(proposal["target_fact_id"])
    base = facts_by_id.get(base_fact_id(proposal))
    if base is None:
        raise FactNotFound("The fact this proposal rewrites no longer exists.")
    if str(base.get("status") or "") == "rejected":
        # Already replaced by another accepted proposal, or rejected by the candidate since
        # the interview started: accepting would bring it back as a new verified fact.
        raise AlreadyDecided("The fact this proposal rewrites was already replaced or rejected.")

    scripted = proposal.get("origin") == "scripted"
    final_text = proposal["text"] if text is None else text.strip()
    reasons: list[str] = []
    if text is not None and redact_contacts(final_text, contact) != final_text:
        reasons.append("contact_data")
    candidate = {**proposal, "text": final_text}
    answers = target_answers(state, target_id)
    reasons += check_proposal(
        candidate,
        answers=answers,
        base_fact=base,
        target_fact_id=target_id,
        dont_know_steps=state.get("dont_know", {}).get(target_id, []),
        contact=contact,
        candidate_text=scripted or text is not None,
        allow_joined_quote=scripted,
    )
    if reasons:
        raise ProposalInvalid(list(dict.fromkeys(reasons)))

    quote = proposal["evidence_quote"]
    return {
        "type": base.get("type"),
        "text": final_text,
        "organization": base.get("organization"),
        "title": base.get("title"),
        "start_date": base.get("start_date"),
        "end_date": base.get("end_date"),
        "metrics": copy.deepcopy(proposal["metrics"]),
        "skills": text_skills(final_text, proposal["skills"], base, answers),
        "source_quote": quote,
        "evidence": interview_evidence(quote, today),
        "status": "verified",
        "visibility": base.get("visibility") or "resume",
        "confidence": 1.0,
        "replaces_fact_id": proposal.get("replaces_fact_id"),
    }


def mark_decided(
    state: dict[str, Any],
    n: int,
    status: str,
    *,
    fact_id: str | None = None,
    text: str | None = None,
) -> dict[str, Any]:
    """Set proposal ``n`` to ``accepted``/``rejected`` (also in the stored turn); return its view.

    ``text`` records the wording the candidate accepted when it differs from the proposal.
    """
    if status not in {"accepted", "rejected"}:
        raise ValueError("status must be accepted or rejected")
    proposal = find_proposal(state, n)
    if proposal.get("status") != "pending":
        raise AlreadyDecided("This proposal was already decided.")
    proposal["status"] = status
    proposal["fact_id"] = fact_id
    if text is not None and text != proposal["text"]:
        proposal["accepted_text"] = text
    for turn in state.get("turns", []):
        for view in turn.get("proposals") or []:
            if view.get("n") == n:
                view["status"] = status
    return proposal_view(proposal)


def supersede_siblings(state: dict[str, Any], n: int) -> list[int]:
    """After proposal ``n`` is accepted, reject the other pending proposals that rewrite the
    same fact (only one rewrite of a fact can be accepted). Returns their numbers."""
    proposal = find_proposal(state, n)
    replaces = proposal.get("replaces_fact_id")
    if not replaces:
        return []
    out = []
    for other in state.get("proposals", []):
        if (
            other.get("n") != n
            and other.get("status") == "pending"
            and other.get("replaces_fact_id") == replaces
        ):
            mark_decided(state, other["n"], "rejected")
            out.append(other["n"])
    return out
