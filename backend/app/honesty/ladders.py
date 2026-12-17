"""Claim-strength ladders: verbs, skill proficiency and achievements.

A cheap, deterministic pre-judge. Each line and each cited fact is cut into verb segments
("Made the Flask API and | helped in the Android app"). A verb in a fact only counts for the
candidate when it is not negated ("not leading it"), not passive with another agent ("was led
by the architect") and not someone else's ("the TL, Deepa, led it"). A line's verb is supported
when a cited fact has a verb at least as strong about an overlapping object. Facts with no
ladder verb fall back to a default for their type, and a fact whose title is a lead title backs
"led".
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.honesty.skills import find_skills, skill_keys
from app.honesty.text import STOPWORDS, Token, clauses, content_words, tokenize, word_list

HELP, WORK, BUILD, LEAD, DIRECT, FOUND = 1, 2, 3, 4, 5, 6
LEVEL_NAMES = {
    HELP: "helped",
    WORK: "worked on",
    BUILD: "built",
    LEAD: "led",
    DIRECT: "directed",
    FOUND: "founded",
}

VERB_LEVELS: dict[str, int] = {}
for _level, _words in (
    (
        HELP,
        "helped help helps helping assisted assist assists assisting contributed contribute "
        "contributes contributing participated participate participates participating involved "
        "shadowed supported",
    ),
    (
        WORK,
        "worked work works working handled handles handling maintained maintains maintaining did "
        "does doing tested tests used uses fixed fixes fixing organised organized organises "
        "organizes organising organizing conducted conducts conducting coordinated coordinates "
        "coordinating took",
    ),
    (
        BUILD,
        "built build builds building developed develop develops developing implemented implement "
        "implements implementing created create creates creating made make makes making wrote "
        "write writes writing rewrote coded engineered designed designing added adds adding "
        "integrated integrates integrating shipped ships shipping delivered delivers delivering "
        "migrated migrates migrating moved automated automates automating programmed deployed "
        "deploys deploying refactored decommissioned optimised optimized introduced rebuilt "
        # Common resume power verbs: each claims at least building the thing.
        "revamped revamping redesigned redesigning re-designed overhauled overhauling authored "
        "authoring scaled scaling modernised modernized modernising modernizing streamlined "
        "streamlining standardised standardized standardising standardizing re-engineered "
        "reengineered crafted crafting constructed constructing devised devising formulated "
        "formulating upgraded upgrading executed executing accelerated accelerating boosted "
        "boosting prototyped prototyping containerised containerized enhanced enhancing "
        "released releasing",
    ),
    (
        LEAD,
        "led lead leads leading owned owns owning headed managed manages managing manage drove "
        "drives driving ran supervised supervises supervising oversaw "
        "oversees overseeing championed steered "
        "launched launching mentored mentoring coached coaching guided guiding transformed "
        "transforming grew growing hired hiring recruited recruiting negotiated negotiating "
        "chaired chairing captained captaining mobilised mobilized governed commanded "
        "presided delegated delegating administered",
    ),
    # A director's scope: "managed 11 people" does not back "directed 11 engineers".
    (DIRECT, "directed directs directing"),
    (
        FOUND,
        "architected architecting spearheaded spearheading founded co-founded cofounded "
        "established establishing pioneered pioneering conceived set-up setup "
        "orchestrated orchestrating masterminded masterminding conceptualised conceptualized "
        "conceptualising conceptualizing envisioned envisioning envisaged invented inventing "
        "originated originating instituted initiated initiating incubated incubating "
        "re-architected rearchitected",
    ),
):
    for _w in _words.split():
        VERB_LEVELS[_w] = _level


def verb_root(word: str) -> str:
    """A crude verb root so "orchestrates", "orchestrated" and "orchestrating" compare equal."""
    w = word.lower().strip("'’.,").replace("iz", "is")
    for suffix in ("ing", "ied", "ed", "es", "s"):
        if len(w) > len(suffix) + 2 and w.endswith(suffix):
            w = w[: -len(suffix)] + ("y" if suffix == "ied" else "")
            break
    if len(w) > 3 and w.endswith("e"):
        w = w[:-1]
    if len(w) > 3 and w[-1] == w[-2] and w[-1] not in "aeiousl":
        w = w[:-1]  # "scrapped" -> "scrap"
    return w


# Roots of every ladder verb: a clause-initial "Orchestrates" or "Mentors" hits by root.
ROOT_LEVELS: dict[str, int] = {}
for _w, _level in VERB_LEVELS.items():
    if _w.endswith(("ed", "ing")):
        ROOT_LEVELS.setdefault(verb_root(_w), _level)

# Clause-initial -ed/-ing words that are not a claim of doing (adjectives, credentials).
NEUTRAL_OPENERS = word_list(
    "experienced skilled interested based using including following according regarding "
    "certified selected awarded promoted received graduated studied learned learnt completed "
    "cleared passed scored earned ranked rated pursuing seeking aspiring attended volunteered "
    "volunteering joined joining moved working leading reporting regarded recognised "
    "recognized nominated shortlisted invited featured published presented listed "
    "qualified specialised specialized trained training interned interning "
    # Quantity words: the number rule checks these against the facts.
    "doubled doubling tripled tripling quadrupled quadrupling halved halving"
)

# Two-word phrases: (first, second) -> level. Checked before single words.
PHRASE_LEVELS: dict[tuple[str, str], int] = {
    ("took", "part"): HELP,
    ("set", "up"): FOUND,
    ("sets", "up"): FOUND,
    ("setting", "up"): FOUND,
    ("responsible", "for"): LEAD,
    ("accountable", "for"): LEAD,
    ("in", "charge"): LEAD,
    ("rolled", "out"): BUILD,
    ("rolls", "out"): BUILD,
    ("rolling", "out"): BUILD,
}

NOUN_MARKERS = word_list(
    "the a an tech technical team project his her my our their its this that as senior "
    "principal staff"
)
TITLE_HEADS = word_list(
    "engineer engineers developer developers manager managers director directors architect "
    "architects lead leads head intern interns analyst analysts consultant consultants "
    "scientist scientists officer president vp cto ceo cio programmer programmers "
    "administrator specialist trainee designer tester founder co-founder executive secretary "
    "coordinator"
)
LEAD_TITLE_WORDS = word_list(
    "lead manager head principal captain secretary coordinator tl em supervisor"
)
DIRECT_TITLE_WORDS = word_list("director chief vp svp president cto ceo cio")
FOUND_TITLE_WORDS = word_list("founder co-founder cofounder")
OTHER_AGENTS = word_list(
    "teammate teammates colleague colleagues lead tl architect manager director senior seniors "
    "someone others he they cto vp mentor"
)
NEGATIONS = word_list("not never no didn't don't without nor")
BE_WORDS = word_list("was were is are been being be got gets")
ABSORB_JOINERS = word_list("to in on with")

DEFAULT_LEVEL_BY_TYPE = {
    "project": BUILD,
    "bullet": WORK,
    "role": WORK,
    "award": WORK,
    "certification": WORK,
    "education": WORK,
    "skill": WORK,
    "language": HELP,
}


@dataclass(frozen=True)
class VerbHit:
    level: int
    word: str
    counted: bool
    words: frozenset[str]
    # The direct object split at joiners ("and", ",", "as well as", "plus", "/").
    objects: tuple[frozenset[str], ...] = ()
    next_word: str = ""


_OBJECT_STOP = word_list(
    "with using in on at for from to by via across into under through during while which that "
    "who as after before so because including"
)


def _conjuncts(tokens: list[Token]) -> tuple[frozenset[str], ...]:
    """Content words of each conjunct of a verb's direct object, up to the first preposition."""
    parts: list[list[Token]] = [[]]
    lows = [t.lower for t in tokens]
    i = 0
    while i < len(tokens):
        low = lows[i]
        # Multi-word joiners: "as well as", "along with", "together with".
        if lows[i : i + 3] == ["as", "well", "as"]:
            parts.append([])
            i += 3
            continue
        if low in {"along", "together"} and lows[i + 1 : i + 2] == ["with"]:
            parts.append([])
            i += 2
            continue
        if low in _OBJECT_STOP:
            break
        if low in {"and", ",", "&", "+", "or", "plus", "/"}:
            parts.append([])
            i += 1
            continue
        parts[-1].append(tokens[i])
        i += 1
    out = tuple(w for w in (content_words(p) for p in parts) if w)
    return out if len(out) >= 2 else ()


def _hit_at(clause: list[Token], i: int) -> tuple[int, int, str] | None:
    """(level, length in tokens, phrase) when a ladder verb starts at ``clause[i]``."""
    tok = clause[i]
    low = tok.lower
    if i + 1 < len(clause):
        pair = (low, clause[i + 1].lower)
        if pair in PHRASE_LEVELS:
            return PHRASE_LEVELS[pair], 2, f"{tok.text} {clause[i + 1].text}"
    level = VERB_LEVELS.get(low)
    if level is None and i == 0:
        # "Orchestrates", "Mentors": present-tense forms of a ladder verb opening a clause.
        level = ROOT_LEVELS.get(verb_root(low))
    if level is None:
        return None
    prev = clause[i - 1].lower if i > 0 else ""
    nxt = clause[i + 1].lower if i + 1 < len(clause) else ""
    # Noun readings: "the lead", "Technical Lead", "Lead Engineer".
    if prev in NOUN_MARKERS and low in {
        "lead",
        "leads",
        "head",
        "build",
        "work",
        "setup",
        "set-up",
    }:
        return None
    if low in {"lead", "leads", "build", "head"} and nxt in TITLE_HEADS:
        return None
    if low == "lead" and i > 0 and clause[i - 1].is_capitalised and clause[i].is_capitalised:
        return None
    if low in _ORG_VERBS and _org_object(clause[i + 1 :]):
        # "Headed engineering", "Oversaw the platform org": a whole function, a director's scope.
        return DIRECT, 1, tok.text
    return level, 1, tok.text


_ORG_VERBS = word_list("headed heads heading oversaw oversees overseeing ran runs running")
_ORG_WORDS = word_list(
    "engineering department departments division divisions org orgs organisation organization "
    "organisations organizations function functions business unit company firm office practice "
    "vertical"
)


def _org_object(rest: list[Token]) -> bool:
    """True when the object right after the verb names an organisation or a whole function."""
    for tok in rest[:4]:
        low = tok.lower
        if low in {"the", "a", "an", "all", "entire", "whole", "of", "its", "our", "their"}:
            continue
        if low in _ORG_WORDS:
            return True
        if low in {"product", "platform", "data", "it", "tech", "technology", "software"}:
            continue
        return False
    return False


def _is_name(tok: Token) -> bool:
    return tok.is_capitalised and tok.lower not in {"i"} and not find_skills(tok.text)


def analyse_verbs(text: str) -> list[VerbHit]:
    """Ladder verbs in ``text`` with whether each counts for the candidate and its object words."""
    cls = clauses(tokenize(text))
    raw: list[tuple[int, int, int, int, str, bool]] = []  # clause, pos, length, level, word, ok
    for ci, clause in enumerate(cls):
        other_subject = False
        last_end = -10
        last_level = 0
        i = 0
        while i < len(clause):
            if clause[i].text == ",":
                i += 1
                continue
            hit = _hit_at(clause, i)
            if hit is None:
                i += 1
                continue
            level, length, word = hit
            # "helped build", "helped in building", "worked on building": one weak claim.
            gap = [t.lower for t in clause[last_end:i]] if last_end >= 0 else []
            if (
                last_level
                and last_level <= WORK
                and 0 <= i - last_end <= 2
                and all(g in ABSORB_JOINERS for g in gap)
            ):
                last_end = i + length
                i += length
                continue
            words_before = [t for t in clause[max(0, i - 3) : i] if t.text != ","]
            prev_words = [t.lower for t in words_before]
            nxt = clause[i + length].lower if i + length < len(clause) else ""
            counted = True
            if any(w in NEGATIONS for w in prev_words[-2:]) or nxt in {"not", "n't"}:
                counted = False
            after = [t.lower for t in clause[i + length : i + length + 4]]
            # Passive with an agent: "was led by the architect", "app built by a teammate".
            if (prev_words and prev_words[-1] in BE_WORDS and "by" in after) or "by" in after[:2]:
                counted = False
            # Another person's action: ", Deepa, led", "Rohan built", "the architect led".
            appositive = (
                i >= 3
                and clause[i - 1].text == ","
                and _is_name(clause[i - 2])
                and (
                    clause[i - 3].text == ","
                    or (i >= 4 and _is_name(clause[i - 3]) and clause[i - 4].text == ",")
                )
            )
            named_subject = (
                i >= 2
                and clause[i - 1].text != ","
                and _is_name(clause[i - 1])
                and clause[i - 1].lower not in VERB_LEVELS
            )
            if appositive or named_subject:
                other_subject = True
            if i >= 1 and clause[i - 1].lower in OTHER_AGENTS:
                other_subject = True
            if other_subject:
                counted = False
            raw.append((ci, i, length, level, word, counted))
            last_end = i + length
            last_level = level
            i += length

    hits: list[VerbHit] = []
    clause_has_hit = {ci for ci, *_ in raw}
    for n, (ci, pos, length, level, word, counted) in enumerate(raw):
        start = 0
        if n > 0 and raw[n - 1][0] == ci:
            start = raw[n - 1][1] + raw[n - 1][2]
        end = len(cls[ci])
        if n + 1 < len(raw) and raw[n + 1][0] == ci:
            end = raw[n + 1][1]
        span: list[Token] = list(cls[ci][start:pos]) + list(cls[ci][pos + length : end])
        last_in_clause = n + 1 >= len(raw) or raw[n + 1][0] != ci
        if last_in_clause:
            # Following verbless clauses belong to this verb ("Built 2 services: policy lookup").
            for cj in range(ci + 1, len(cls)):
                if cj in clause_has_hit:
                    break
                span.extend(cls[cj])
        if n == 0:
            for cj in range(0, ci):
                span.extend(cls[cj])
        objects = _conjuncts(list(cls[ci][pos + length : end]))
        after_tok = cls[ci][pos + length].lower if pos + length < len(cls[ci]) else ""
        hits.append(VerbHit(level, word, counted, content_words(span), objects, after_tok))
    return hits


def fact_title_level(fact: dict[str, Any]) -> int:
    title = fact.get("title")
    if not isinstance(title, str):
        return 0
    words = set(re.split(r"[^a-z-]+", title.lower()))
    if words & FOUND_TITLE_WORDS:
        return FOUND
    if words & DIRECT_TITLE_WORDS:
        return DIRECT
    if words & LEAD_TITLE_WORDS:
        return LEAD
    return 0


def fact_words(fact: dict[str, Any]) -> frozenset[str]:
    parts = [fact.get("text"), fact.get("organization"), fact.get("title")]
    return content_words(tokenize(" ".join(p for p in parts if isinstance(p, str))))


def _support(words: frozenset[str], fact_hits: list[tuple[dict[str, Any], list[VerbHit]]]) -> int:
    """The strongest verb level the cited facts back for a claim about ``words``."""
    explicit: list[int] = []
    for fact, hits in fact_hits:
        for fh in hits:
            if fh.counted and (not words or words & fh.words):
                explicit.append(fh.level)
        title_level = fact_title_level(fact)
        if title_level and (not words or words & fact_words(fact)):
            explicit.append(title_level)
    if not explicit:
        # A fact about the same thing whose verb points elsewhere ("tested it").
        for fact, hits in fact_hits:
            if words & fact_words(fact):
                explicit.extend(fh.level for fh in hits if fh.counted)
    if explicit:
        return max(explicit)
    defaults = [
        fact_title_level(fact) or DEFAULT_LEVEL_BY_TYPE.get(str(fact.get("type")), WORK)
        for fact, hits in fact_hits
        if not hits
    ]
    return max(defaults, default=0)


def unknown_openers(text: str) -> list[tuple[str, frozenset[str]]]:
    """Clause-initial -ed/-ing verbs that are not on the ladder, with the clause's words.

    "Orchestrated the dashboard", "Reimagining onboarding": a verb the ladder does not know is
    still a claim of doing something. The caller fails closed on it.
    """
    out: list[tuple[str, frozenset[str]]] = []
    for clause in clauses(tokenize(text)):
        words = [t for t in clause if t.text != ","]
        if not words:
            continue
        tok = words[0]
        low = tok.lower
        if not re.fullmatch(r"[a-z][a-z-]*(?:ed|ing)", low) or len(low) <= 4:
            continue
        if low in VERB_LEVELS or low in NEUTRAL_OPENERS or low in STOPWORDS:
            continue
        if len(words) > 1 and (low, words[1].lower) in PHRASE_LEVELS:
            continue
        if find_skills(tok.text):
            continue
        out.append((tok.text, content_words(words[1:])))
    return out


def _fact_has_own_verb(fact: dict[str, Any], root: str) -> bool:
    """The fact uses the same verb for the candidate, not under a weaker one ("helped improve")."""
    toks = [t for t in tokenize(str(fact.get("text") or "")) if t.is_word]
    for i, tok in enumerate(toks):
        if verb_root(tok.lower) != root:
            continue
        before = [t.lower for t in toks[max(0, i - 3) : i]]
        weak = False
        for j, word in enumerate(reversed(before)):
            level = VERB_LEVELS.get(word)
            if level is not None:
                weak = level <= WORK
                break
            if word in NEGATIONS:
                weak = True
                break
            if word not in ABSORB_JOINERS or j >= 2:
                break
        if not weak:
            return True
    return False


def _explicit(
    words: frozenset[str], fact_hits: list[tuple[dict[str, Any], list[VerbHit]]]
) -> tuple[list[int], list[int]]:
    """Levels of counted and of uncounted (someone else's, negated) verbs about ``words``."""
    counted: list[int] = []
    other: list[int] = []
    for _fact, hits in fact_hits:
        for fh in hits:
            if words & fh.words:
                (counted if fh.counted else other).append(fh.level)
    return counted, other


_PARTICIPLE_NEXT = word_list("during at in with for as from on using under")


def _descriptive(hit: VerbHit) -> bool:
    """'App ..., built during a hackathon': a participle describing the project, not a claim."""
    return hit.word.lower().endswith(("t", "ed")) and hit.next_word in _PARTICIPLE_NEXT


def verb_findings(
    text: str,
    facts: list[dict[str, Any]],
    related: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Each counted verb in ``text`` that is stronger than every cited fact supports.

    Fails closed on verbs the ladder does not know: when the cited facts back at most "worked
    on", a clause-initial -ed/-ing verb that is not on the ladder counts as "built" unless a
    cited fact uses the same verb for the candidate.
    """
    findings: list[str] = []
    fact_hits = [(f, analyse_verbs(str(f.get("text") or ""))) for f in facts]
    related_hits = [
        (f, [h for h in analyse_verbs(str(f.get("text") or "")) if not _descriptive(h)])
        for f in related or []
    ]
    for hit in analyse_verbs(text):
        if not hit.counted:
            continue
        support = _support(hit.words, fact_hits)
        if hit.level > support:
            have = LEVEL_NAMES.get(support, "no matching verb")
            findings.append(
                f"'{hit.word}' claims more than the cited facts, which support at most '{have}'"
            )
            continue
        cited_counted, _ = _explicit(hit.words, fact_hits)
        if not cited_counted and related_hits:
            # Selective citation: the cited facts back the verb only by default (a verbless
            # project fact), while an uncited verified fact about the same thing qualifies it.
            rel_counted, rel_other = _explicit(hit.words, related_hits)
            if (rel_counted and max(rel_counted) < hit.level) or (
                rel_other and max(rel_other) >= hit.level and not rel_counted
            ):
                have = LEVEL_NAMES.get(max(rel_counted, default=0), "someone else did it")
                findings.append(
                    f"'{hit.word}' is backed only by neutral cited facts; an uncited verified fact "
                    f"about the same thing says '{have}'"
                )
                continue
        # Each object joined by "and" needs its own support ("built the app and the API").
        for obj in hit.objects:
            counted, _ = _explicit(obj, fact_hits + related_hits)
            if counted and max(counted) < hit.level:
                findings.append(
                    f"'{hit.word}' is applied to '{' '.join(sorted(obj))}', for which the facts "
                    f"support at most '{LEVEL_NAMES[max(counted)]}'"
                )
                break
    for word, words in unknown_openers(text):
        support = _support(words, fact_hits)
        if support > WORK:
            continue
        root = verb_root(word)
        if any(_fact_has_own_verb(fact, root) for fact in facts):
            continue
        have = LEVEL_NAMES.get(support, "no matching verb")
        findings.append(
            f"'{word}' is not a verb the checker knows; the cited facts support at most "
            f"'{have}', so it is treated as a stronger claim"
        )
    return findings


# ---------------------------------------------------------------- proficiency

PROF_WORDS: dict[str, int] = {
    "familiar": 1,
    "familiarity": 1,
    "basic": 1,
    "basics": 1,
    "beginner": 1,
    "exposure": 1,
    "novice": 1,
    "elementary": 1,
    "introductory": 1,
    "touched": 1,
    "intermediate": 2,
    "hands-on": 2,
    "proficient": 3,
    "proficiency": 3,
    "skilled": 3,
    "strong": 3,
    "solid": 3,
    "fluent": 3,
    "expert": 4,
    "experts": 4,
    "expertise": 4,
    "advanced": 4,
    "mastery": 4,
    "master": 4,
    "deep": 4,
    "extensive": 4,
    "in-depth": 4,
    "specialist": 4,
}
PROF_PHRASES: dict[tuple[str, str], int] = {
    ("working", "knowledge"): 2,
    ("knowledge", "of"): 2,
    ("some", "experience"): 2,
}
PROF_NAMES = {1: "familiar", 2: "working knowledge", 3: "proficient", 4: "expert"}
DEFAULT_PROFICIENCY = 3


def _proficiency_hits(text: str) -> list[tuple[int, str, int]]:
    """(level, word, clause index) for non-negated proficiency words outside skill names."""
    skill_spans = [(m.start, m.end) for m in find_skills(text)]
    out: list[tuple[int, str, int]] = []
    for ci, clause in enumerate(clauses(tokenize(text))):
        words = [t for t in clause if t.text != ","]
        i = 0
        while i < len(words):
            tok = words[i]
            i += 1
            if any(s <= tok.start < e for s, e in skill_spans):
                continue
            level = None
            if i < len(words):
                level = PROF_PHRASES.get((tok.lower, words[i].lower))
                if level is not None:
                    i += 1
            level = level or PROF_WORDS.get(tok.lower)
            if level is None:
                continue
            if any(w.lower in NEGATIONS for w in words[max(0, i - 3) : i - 1]):
                continue
            out.append((level, tok.text, ci))
    return out


def _clause_skills(text: str) -> dict[int, set[str]]:
    cls = clauses(tokenize(text))
    out: dict[int, set[str]] = {}
    for ci, clause in enumerate(cls):
        if not clause:
            continue
        span = text[clause[0].start : clause[-1].end]
        out[ci] = {m.key for m in find_skills(span)}
    return out


def _fact_skill_keys(fact: dict[str, Any]) -> set[str]:
    keys = skill_keys(s for s in (fact.get("skills") or []) if isinstance(s, str))
    keys |= {m.key for m in find_skills(str(fact.get("text") or ""))}
    return keys


def proficiency_findings(text: str, facts: list[dict[str, Any]]) -> list[str]:
    findings: list[str] = []
    by_clause = _clause_skills(text)
    fact_levels = [
        (_fact_skill_keys(f), [lvl for lvl, _w, _c in _proficiency_hits(str(f.get("text") or ""))])
        for f in facts
    ]
    for level, word, ci in _proficiency_hits(text):
        for skill in sorted(by_clause.get(ci, set())):
            explicit = [lvl for keys, levels in fact_levels if skill in keys for lvl in levels]
            support = max(explicit) if explicit else DEFAULT_PROFICIENCY
            if level > support:
                findings.append(
                    f"'{word}' for {skill} is stronger than the cited facts "
                    f"('{PROF_NAMES[support]}')"
                )
    return findings


# ---------------------------------------------------------------- achievements

_ACH_PATTERNS: list[tuple[re.Pattern[str], int]] = [
    (re.compile(r"\b(won|wins|winner|winners|winning|champions?|gold)\b", re.I), 4),
    (re.compile(r"\b(first|1st)\s+(place|prize|rank|position|runner)\b", re.I), 4),
    # Ordinal and ranking wording for a win: "Ranked first", "Topped", "rank 1", "#1".
    (re.compile(r"\b(topped|topping|tops)\b", re.I), 4),
    (
        re.compile(
            r"\b(?:ranked|rank|came|finished|placed|stood|secured|bagged|clinched|grabbed|took|"
            r"won|got)\s+(?:the\s+)?(?:#\s*)?(?:first|1st|top|1|one(?!\s+of\b)|number\s+one|no\.?\s*1)"
            r"(?![\d.,]|\s+\d)",
            re.I,
        ),
        4,
    ),
    (re.compile(r"(?<![\w#])#\s?1(?![\d.,])|\bnumber\s+one\b|\bno\.\s?1(?!\d)", re.I), 4),
    (re.compile(r"\btop\s+(?:rank|ranker|team|spot|position|prize|honou?rs|scorer)\b", re.I), 4),
    (
        re.compile(
            r"\b(?:first|1st|top)\b"
            r"(?![-\s]*(?:\d|year|time|half|round|week|month|day|semester|phase|version|release|"
            r"ten|five|three|hundred|of\s+(?:the\s+)?(?:\d|its|their|many)))"
            r"(?=.*\b(?:hackathon|contest|competition|olympiad|challenge|codesprint|quiz|"
            r"championship)s?\b)",
            re.I,
        ),
        4,
    ),
    (re.compile(r"\b(runners?-up|silver)\b", re.I), 3),
    (re.compile(r"\b(second|2nd|third|3rd)\s+(place|prize|position)\b", re.I), 3),
    (re.compile(r"\b(bronze)\b", re.I), 3),
    (re.compile(r"\b(finalists?|finals|shortlisted|semi-?finalists?|top\s+\d+)\b", re.I), 2),
    (re.compile(r"\b(rank|ranked)\s+\d+", re.I), 2),
    (re.compile(r"\b(participated|participants?|participation)\b", re.I), 1),
]


def achievement_level(text: str) -> int:
    level = 0
    for pattern, lvl in _ACH_PATTERNS:
        for m in pattern.finditer(text or ""):
            before = (text or "")[max(0, m.start() - 8) : m.start()].lower()
            if re.search(r"\b(not|never|no)\s+$", before):
                continue
            level = max(level, lvl)
    return level


def achievement_findings(text: str, facts: list[dict[str, Any]]) -> list[str]:
    level = achievement_level(text)
    if not level:
        return []
    supports: list[int] = []
    for fact in facts:
        fact_level = achievement_level(str(fact.get("text") or ""))
        if not fact_level and fact.get("type") == "award":
            fact_level = 4  # a recognition award with no placing: "won the award" is fair
        supports.append(fact_level)
    support = max(supports, default=0)
    if level > support:
        return [f"achievement claim is stronger than the cited facts (level {level} > {support})"]
    return []


# ---------------------------------------------------------------- expired certifications

_CURRENT_RE = re.compile(r"\b(active|current|currently|valid|ongoing|in good standing)\b", re.I)


def expired_cert_findings(text: str, facts: list[dict[str, Any]], today: str) -> list[str]:
    """A line that calls a certification current while a cited fact says it expired."""
    m = _CURRENT_RE.search(text or "")
    if not m:
        return []
    for fact in facts:
        if fact.get("type") != "certification":
            continue
        end = fact.get("end_date")
        expired = "expired" in str(fact.get("text") or "").lower()
        if isinstance(end, str) and end[:7] < today:
            expired = True
        if expired:
            return [f"'{m.group(0)}' but cited fact {fact.get('id')} says it expired"]
    return []
