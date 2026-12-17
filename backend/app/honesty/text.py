"""Small text helpers shared by the honesty rules: tokens, clauses, stems and word lists.

Everything here is deterministic and dependency-free. None of it ever logs text.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

# A word (letters/digits with inner . ' + # - & joins, e.g. "Node.js", "C++", "set-up",
# "1.5") or one punctuation mark that matters for clause structure.
_TOKEN_RE = re.compile(
    r"[A-Za-z0-9]+(?:['’.+#&-]+[A-Za-z0-9]+)*(?:\+\+|#)?"
    r"|[;:.,()!?|\[\]–—]"
    r"|(?<=\s)-(?=\s)"
)

# Tokens that end a clause. A comma does not: it is kept for appositive detection.
BOUNDARIES = frozenset({";", ":", ".", "(", ")", "!", "?", "|", "[", "]", "–", "—", "-"})


@dataclass(frozen=True)
class Token:
    text: str
    start: int
    end: int

    @property
    def lower(self) -> str:
        return self.text.lower()

    @property
    def is_word(self) -> bool:
        return self.text[0].isalnum()

    @property
    def is_capitalised(self) -> bool:
        return self.text[0].isupper()


def tokenize(text: str) -> list[Token]:
    return [Token(m.group(0), m.start(), m.end()) for m in _TOKEN_RE.finditer(text or "")]


def clauses(tokens: list[Token]) -> list[list[Token]]:
    """Split tokens into clauses at hard punctuation. Commas stay inside a clause."""
    out: list[list[Token]] = [[]]
    for tok in tokens:
        if tok.text in BOUNDARIES:
            if out[-1]:
                out.append([])
            continue
        out[-1].append(tok)
    return [c for c in out if c]


def sentence_starts(text: str) -> set[int]:
    """Character offsets of words that start the text or follow hard punctuation."""
    starts: set[int] = set()
    at_start = True
    for tok in tokenize(text):
        if tok.text in BOUNDARIES:
            at_start = True
            continue
        if tok.text == ",":
            at_start = False
            continue
        if at_start:
            starts.add(tok.start)
        at_start = False
    return starts


def stem(word: str) -> str:
    """A deliberately tiny stemmer: plural and possessive endings only."""
    w = word.lower().strip("'’.,")
    if w.endswith(("'s", "’s")):
        w = w[:-2]
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        return w[:-1]
    return w


def word_list(words: str) -> frozenset[str]:
    """A frozenset from a whitespace-separated word list (keeps long lists readable)."""
    return frozenset(words.split())


STOPWORDS = word_list(
    """
    a an the and or but nor of to in on at by for from with without into onto over under via per
    as is are was were be been being am it its it's this that these those there their them they
    he she his her him we our us i me my mine you your yours who whom which what when where why
    how all any both each every few more most other some such no not only own same so than too
    very can will just also up down out off about after before during while within across along
    including include includes etc using use used one's s t
    """
)


def content_words(tokens: Iterable[Token]) -> frozenset[str]:
    """Lower-cased, stemmed words of a span, without stopwords and bare numbers."""
    words: set[str] = set()
    for tok in tokens:
        if not tok.is_word:
            continue
        for part in re.split(r"[-/]", tok.lower):
            s = stem(part)
            if not s or s in STOPWORDS or re.fullmatch(r"[\d.,]+", s):
                continue
            words.add(s)
    return frozenset(words)


def word_set(text: str) -> set[str]:
    """Every normalised word of ``text`` (and its parts and adjacent-pair joins) for lookups."""
    words: set[str] = set()
    toks = [t for t in tokenize(text) if t.is_word]
    prev: str | None = None
    for tok in toks:
        low = tok.lower.strip("'’.")
        variants = {low, stem(low), low.replace(".", ""), low.replace("-", "")}
        for part in re.split(r"[-/.&'’]", low):
            if part:
                variants.add(part)
                variants.add(stem(part))
        words.update(v for v in variants if v)
        if prev is not None:
            words.add(prev + low)
        prev = low
    return words


# Words that are ordinary English (verbs, adjectives, function words) when they open a sentence.
# A capitalised sentence-initial word in this list is not treated as a proper name.
COMMON_WORDS = word_list(
    """
    a an the and or but for of to in on at by with from as into over under about around approx
    approximately nearly almost roughly over more than less up i we our my also then this that these
    those it its each every both all some any no not only own same new first second third last next
    final early late current currently previously formerly recently now today overall total team
    teams client clients member members part partner partners role key main core primary various
    multiple several many few one two three four five six seven eight nine ten
    led lead leads leading built build builds building made make makes making wrote write writes
    writing rewrote ran run runs running cut cuts set sets won win wins got get gets kept keep
    brought bring drove drive took take takes gave give became become saw see met meet grew grow
    held hold oversaw oversee taught teach sold spent spend began begin shipped ship did do does
    done had has have having was were is are been being went go goes put puts found find
    helped help helps assisted assist contributed contribute participated participate supported
    support involved worked work works handled handle maintained maintain tested test used use
    uses developed develop implemented implement created create designed design delivered deliver
    integrated integrate added add migrated migrate moved move automated automate optimised
    optimized optimise optimize improved improve reduced reduce increased increase owned own
    managed manage headed directed mentored mentor coached coach hired hire trained train
    organised organized organise organize conducted conduct coordinated coordinate reviewed review
    fixed fix resolved resolve debugged debug deployed deploy launched launch released release
    wrote authored presented present published publish received receive earned earn achieved
    achieve awarded rated reached reach ranked rank secured secure completed complete cleared
    clear passed pass scored score solved solve learnt learned learn studied study volunteered
    volunteer reported reports report responsible accountable drove spearheaded architected
    established founded pioneered championed steered set-up setup decommissioned replaced
    rebuilt refactored modernised modernized scaled scale shipped streamlined standardised
    standardized introduced defined planned plan analysed analyzed researched prototyped
    collaborated partnered liaised communicated handled ensured enabled drove raised lowered
    sped speed brought cut saved save hands-on end-to-end cross-functional full-stack fullstack
    backend back-end frontend front-end software senior junior experienced strong solid good
    excellent proven quick fast self hard team-player smart open-source opensource open
    final-year final year semester summer winter spring autumn weekend daily weekly monthly
    nightly quarterly annual annually yearly
    consume consumed consumes hold holds own owns serve serves run review mentor lead manage
    proficient familiar expert skilled strong solid fluent knowledge working hands-on exposure
    basic advanced intermediate certified certification certificate award winner finalist
    rated rating reports holds part member responsible reduce cut grew brought
    """
)

MONTHS = word_list(
    """
    jan feb mar apr may jun jul aug sep sept oct nov dec january february march april june july
    august september october november december
    """
)

# Capitalised tokens that are never treated as unsupported names on their own.
GENERIC_CAPS = (
    word_list(
        """
    i api apis ui ux db cli sdk url urls json csv csvs pdf http https sql html css ok vs etc
    inr rs usd eur gbp lpa ctc fy q1 q2 q3 q4 h1 h2 kpi kpis sla slas mvp poc pr prs mr mrs
    india indian sr jr
    """
    )
    | MONTHS
)


def is_common_word(word: str) -> bool:
    low = word.lower().strip("'’.,")
    if low in COMMON_WORDS or low in STOPWORDS:
        return True
    # Third-person verbs: "Builds", "Manages", "Consumes".
    if low.endswith("s") and (low[:-1] in COMMON_WORDS or low[:-2] in COMMON_WORDS):
        return True
    return bool(re.fullmatch(r"[a-z]+(?:ed|ing|ly)", low)) and len(low) > 4
