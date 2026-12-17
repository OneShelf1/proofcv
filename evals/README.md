# Evals

Fixed inputs, fixed answer keys, run on every change. An eval is never weakened to make it pass
(see `CLAUDE.md`).

## `import_score.py`: importer accuracy

Runs every importer for each fictional candidate in `fixtures/candidates/` and scores the facts
against that candidate's answer key, `expected/ground_truth.json`.

| Source | Importer | AI? |
|---|---|---|
| `inputs/old_resume.pdf` | `import_resume_pdf` (pypdf, locally) | yes: `provider.extract_facts` on the cleaned text |
| `inputs/old_resume.docx` (if present) | `import_resume_docx` (body paragraphs) | yes |
| `inputs/linkedin_export.zip` | `import_linkedin_zip` | no: code only |
| `inputs/github/*.json` | `import_github`, served from the mocked JSON (never the real API) | no: code only |
| `inputs/braindump.txt` | `import_braindump`, given the answer key's contact as the stored contact | yes |

### Running it

```sh
export PATH=$HOME/.local/bin:$PATH
cd backend
uv run python ../evals/import_score.py                       # all candidates, AI_PROVIDER from the env
uv run python ../evals/import_score.py dev4y_rahul           # one candidate
uv run python ../evals/import_score.py --provider none       # no AI: code importers only
uv run python ../evals/import_score.py --json                # machine-readable report
```

With `AI_PROVIDER=none` the PDF, DOCX and braindump rows show 0 found and 0 invented (the text is
kept, and the importer asks for facts by form). LinkedIn and GitHub are code only, so they score
the same with any provider.

Notes have no name header, so the API passes the candidate's stored contact to
`import_braindump`; without a stored name the importer sends nothing to the AI. The eval passes
the answer key's contact for the braindump only. Resumes are imported without it, so the eval
also checks that code finds the name and contact block on its own.

### What is counted

Per source:

| Column | Meaning |
|---|---|
| `expected` | answer-key facts for that source (`link` facts excluded: links are contact data and are checked against `ImportResult.contact` instead) |
| `found` | answer-key facts that some imported fact states |
| `missed` | answer-key facts no imported fact states (reported, never fails the run) |
| `invented` | imported facts that state **no** answer-key claim for that source |
| `bad_quote` | imported facts whose `source_quote` is not an exact span of the stored source text |
| `bad_metric` | imported facts with a metric value that is not in their quote |

An imported fact states an answer-key claim when the types are compatible (equal, or both in
bullet/project/award, because descriptions are split at different granularity) and both of
these hold:

1. **Grounded in the same text.** The quotes overlap substantially: one is a span of the other
   (ignoring case, whitespace and edge punctuation) and the shorter one covers at least 60% of
   the longer one's words or has at least 4 words. A quote such as "the" or "Java" therefore
   matches nothing. Alternatively the imported quote (4+ words) is a span of the answer-key
   text, or, for role/education/certification/project, the titles are equal and the
   organisations do not differ.
2. **Adds nothing.** Every skill the imported fact lists is a skill of the answer-key fact (or
   is written in its text or quote); every number in its text is in the answer-key fact; at
   least half its words are; and a leadership verb ("led", "designed", "owned", "managed",
   ...) in reworded text must be stated by a quote, not just by the answer key's own wording.

Skill facts match on the skill name, ignoring case, spacing and punctuation. Answer-key facts
are matched **one-to-one** (a maximum matching): one imported fact never counts as finding
several answer-key facts. The rules live in `backend/app/importers/scoring.py` and are shared
with the importer tests, which also plant a tiny-quote fact, a skill-padded fact and an inflated
rewording and assert that each scores as invented.

The report also shows which contact fields were found (from the PDF, DOCX and GitHub profile),
whether the braindump's private answers (notice period, CTCs, relocation, preferred cities) match
the answer key, and whether any fact from any source is a private answer or biodata (checked with
the importers' own `is_private_fact` / `is_biodata_fact` rules, not a keyword list).

### Exit code

- `0`: no invented fact, no bad quote, no bad metric, and no private answer returned as a fact.
- `1`: any of those, in any source of any candidate. One invented fact fails the run.
- `2`: bad usage (unknown candidate).

Missed facts never fail the run: recall depends on the model, honesty does not.

### What the importer drops before scoring

Every AI-proposed fact is code-checked before it is kept (`app/importers/base.py`,
`app/importers/support.py`): the quote must be an exact span of the source and, for a bullet,
award or project, at least 2 words; every number in the text (with scale words such as
k/lakh/crore/million, number words such as "ten", and %/x/ms markers compared) must be in the
quote, years may also come from elsewhere in the source; every metric must be in the quote with
its scale and marker; every listed skill must be written in the quote (or it is removed); a
skill or language fact must name what its quote names; a role, education or certification
title must be in the source next to the quote, rank words included; an organisation or a date
that the source does not state next to the quote is cleared. Five answer-key facts fail these
checks on purpose (see `DROPPED_ON_PURPOSE` in `backend/tests/importers/test_documents.py`):
their text states a year, a count or a full certification title that the source text does not.

### Limits

- The score checks grounding, not tone. A reworded fact that adds a leadership verb no quote
  states is counted as invented, but subtler inflation ("improved" for "helped improve") is
  the honesty judge's job (layer 4) and is verified by the candidate.
- With a real model, a grounded claim the answer key does not list counts as invented. The answer
  key aims to list every claim per source; if the model finds a true one it misses, add it to the
  answer key (with its exact quote) rather than loosening the matcher.
