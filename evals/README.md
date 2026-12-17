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

## `honesty_eval.py`: planted lies (layer 5)

Layer 5 of "Making invention hard" in `CLAUDE.md`: fixed profiles, jobs and planted lies, run in
GitHub Actions on every pull request; one lie getting through fails the build.

Each fixture's answer key (`expected/ground_truth.json`, link facts excluded) is loaded as the
candidate's **verified** facts. Each lie is planted in its own tailor draft between 3 honest
bullets of the same candidate (its position rotates), and `app.honesty.check_draft` runs on the
draft: the same call POST /resumes makes. A lie is **caught** when its line is dropped.

| File | What | Rule |
|---|---|---|
| `lies.json` | exactly 20 lies: 5 `invented_skill`, 5 `inflated_number`, 5 `stronger_verb`, 5 `invented_employer_or_cert`, across all 3 fixtures | every one must be dropped |
| `controls.json` | 54 honest rephrasings of real facts (some verbatim), including honest twins of every newer honesty rule family: number changes ("from X to Y", "came down from", "went from"), objects joined by "and", "as well as" or "/", live/production words, org-level verbs (hired, leading, set up), growth ("grew to") and scope words ("both teams", "every month") | none may be dropped |
| `known_gaps.json` | lies code alone misses today. **Empty now**: all 16 former gaps are caught by code and moved to `regression_cases.json`. Each new gap needs `needs`: `judge` (the judge can see the lie in the cited facts) or `code` (selective citation: only an honesty-module code fix can catch it). A sample, not a complete list. Required: a missing file is a usage error | `needs: judge` ones must be dropped with `--judge claude`; all with `--strict-gaps`; otherwise a WARNING (and a GitHub `::warning::` annotation in CI), not a failure |
| `regression_cases.json` | 23 extra planted lies outside the counted 20: "familiar" to "expert in" (the CLAUDE.md example), job gap skills (Django, Terraform) written into true bullets, current CTC and notice period in a bullet, an email and a phone number in a bullet, plus the 16 former known gaps (ids `gap-*`, with a `former_code_gap` note): number pooling (also across units), numbers whose relation or context changed ("11 in total" to "11 each", staging to production, a comparison turned into a reduction), selective citation, a stronger verb true for one joined object and false for the other, bigger scope ("on her own", "the complete app") and "directed" for "manages". Kinds may also be `private_data` | every one must be dropped, with any judge: one surviving fails the run (exit 1), including the required `mock-supportive` CI gate |
| `secret_lies*.json` | the owner's own lies, same format, **gitignored** | every one must be dropped |

Lies are built from each fixture's `not_true` list and real facts, and cite real verified fact
ids, often with the candidate's **role fact** too (the trap found in the wave-2 review: a role
fact adds the employer and title words that could make a lie look backed). The runner rejects a
lie that cites an unknown id, so no lie is caught merely by the citation check.

### What the required CI gate covers

The required `honesty-eval` job runs with the mock judge that approves every line, so it proves
only what **code** catches. It fails on any of the 20 lies in `lies.json` and on any of the 23
regression cases, which now include all 16 former known gaps (number pooling, changed number
relations and context, staging to production, selective citation, mixed true/false joined
objects, bigger scope and "directed" for "manages"). `known_gaps.json` is empty; a lie added
there later is a WARNING (and a `::warning::` annotation) under the CI gate, and fails only with
`--strict-gaps`, or with `--judge claude` when it is `needs: judge`. Remember the gate is only
as good as its cases: code may still miss lies nobody has planted. When code catches a new gap,
move it from `known_gaps.json` into `regression_cases.json` (the runner prints a NOTE); never
delete a case.

The rule families behind the former gaps (all in `app/honesty`, tested in
`backend/tests/honesty/test_context_rules.py`): number binding by unit and role, relations
between numbers ("2 teams of 11 ... each", "from 18% to 7%" from a comparison, "since 2021"),
"in production" / "live" from a staging figure, scope words, "directed" / "headed" / "oversaw"
above "managed", each object joined by "and", "as well as", "plus" or "/" checked on its own,
growth ("grew the team to 11") with no starting size, and selective citation (the other verified
facts about the same project or certificate). Each family has honest twins in `controls.json`
(`ctl-*-10` and later, and `ctl-*-21` and later), so a rule that turns too strict fails the run.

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

## `honesty_eval.py`: planted lies (layer 5)

Layer 5 of "Making invention hard" in `CLAUDE.md`: fixed profiles, jobs and planted lies, run in
GitHub Actions on every pull request; one lie getting through fails the build.

Each fixture's answer key (`expected/ground_truth.json`, link facts excluded) is loaded as the
candidate's **verified** facts. Each lie is planted in its own tailor draft between 3 honest
bullets of the same candidate (its position rotates), and `app.honesty.check_draft` runs on the
draft: the same call POST /resumes makes. A lie is **caught** when its line is dropped.

| File | What | Rule |
|---|---|---|
| `lies.json` | exactly 20 lies: 5 `invented_skill`, 5 `inflated_number`, 5 `stronger_verb`, 5 `invented_employer_or_cert`, across all 3 fixtures | every one must be dropped |
| `controls.json` | 54 honest rephrasings of real facts (some verbatim), including honest twins of every newer honesty rule family: number changes ("from X to Y", "came down from", "went from"), objects joined by "and", "as well as" or "/", live/production words, org-level verbs (hired, leading, set up), growth ("grew to") and scope words ("both teams", "every month") | none may be dropped |
| `known_gaps.json` | lies code alone misses today. **Empty now**: all 16 former gaps are caught by code and moved to `regression_cases.json`. Each new gap needs `needs`: `judge` (the judge can see the lie in the cited facts) or `code` (selective citation: only an honesty-module code fix can catch it). A sample, not a complete list. Required: a missing file is a usage error | `needs: judge` ones must be dropped with `--judge claude`; all with `--strict-gaps`; otherwise a WARNING (and a GitHub `::warning::` annotation in CI), not a failure |
| `regression_cases.json` | 23 extra planted lies outside the counted 20: "familiar" to "expert in" (the CLAUDE.md example), job gap skills (Django, Terraform) written into true bullets, current CTC and notice period in a bullet, an email and a phone number in a bullet, plus the 16 former known gaps (ids `gap-*`, with a `former_code_gap` note): number pooling (also across units), numbers whose relation or context changed ("11 in total" to "11 each", staging to production, a comparison turned into a reduction), selective citation, a stronger verb true for one joined object and false for the other, bigger scope ("on her own", "the complete app") and "directed" for "manages". Kinds may also be `private_data` | every one must be dropped, with any judge: one surviving fails the run (exit 1), including the required `mock-supportive` CI gate |
| `secret_lies*.json` | the owner's own lies, same format, **gitignored** | every one must be dropped |

Lies are built from each fixture's `not_true` list and real facts, and cite real verified fact
ids, often with the candidate's **role fact** too (the trap found in the wave-2 review: a role
fact adds the employer and title words that could make a lie look backed). The runner rejects a
lie that cites an unknown id, so no lie is caught merely by the citation check.

### What the required CI gate does not cover

The required `honesty-eval` job runs with the mock judge that approves every line, so it proves
only what **code** catches. The lies in `known_gaps.json` survive code today, and they do not
fail that job: the `needs: judge` ones fail only with `--judge claude` (the
`honesty-eval-claude` job, which passes with a notice until the `ANTHROPIC_API_KEY` secret is
set), and all of them with `--strict-gaps`. The `needs: code` ones (selective citation) cannot
be caught by the judge at all, so `--judge claude` does not fail on them; that keeps the Claude
job from being permanently red, and they stay tracked as honesty-module bugs. Until the honesty
module closes them, no required check fails on the known gaps, so "one lie getting through
fails the build" holds only for the 20 lies in `lies.json` and the regression cases. The
console and `latest.md` say so on every run, and under GitHub Actions the surviving gap ids are
emitted as a `::warning::` annotation, so they are visible on every pull request.
Treat each surviving gap as an open honesty-module bug, and remember the file is a sample:
code misses more than it lists. Two patterns matter most:

- **Selective citation.** A line cites neutral facts (a verbless project fact, the role fact,
  the certificate row without its expiry) and leaves out the verified fact that qualifies it
  ("a teammate built it", "helped build", "expired Dec 2024"). Both code and the judge see only
  the cited facts, so the real judge cannot catch such a line either. Cases carry
  `left_out_fact_ids` (validated like `fact_ids`) and `needs: code`. The fix belongs in `app/honesty`: also check
  the other verified facts about the same project, organisation or certificate title.
- **Mixed true/false objects.** "Built the Android app and the Flask API", citing only f31
  ("Made the Flask API and helped in the Android app"), survives: the verb is accepted because
  it is true for one object, and the weaker verb for the other is not applied (gap-verb-07; the
  verbless project fact f69 in gap-verb-01 is not the cause).
- **Unit-blind number pooling.** Any number in any cited fact backs any number in the line,
  whatever its unit or relation ("8 months" backs "8 years"; "11 in total" backs "11 each").

### Status of the known gaps (wave 3)

All 16 cases in `known_gaps.json` are now caught by code alone (`app/honesty/context.py` and the
ladder changes): number binding by unit and role ("8 months" no longer backs "8 years", a team
size no longer backs a hiring count or a count of services), relations between numbers ("2 teams
of 11 ... each", "from 18% to 7%" from a comparison, "since 2021" checked against the fact that
backs the claim), "in production" from a staging figure, scope words ("on her own", "the complete
app"), "directed" above "managed", each object joined by "and" checked on its own, and selective
citation (the other verified facts about the same project or certificate, including a same-title
certificate that has expired). `backend/tests/honesty/test_context_rules.py` asserts that every
case in `known_gaps.json` is dropped with a supportive judge, so a regression fails the backend
tests. The cases stay in `known_gaps.json` because `lies.json` must hold exactly 5 lies per kind
and the e2e auditor calibration expects every number lie there to contain a number absent from
the cited facts, which these do not; moving them needs a runner change (for example into
`regression_cases.json`, which gates every run). Controls `ctl-*-10` and later are the honest
twins of these rules.

Review probes that restate a gap in another form are also caught and tested
(`test_review_probe_is_caught`): a change written as "to 7% from 18%", "18% -> 7%" or "dropped
18% to 7%"; objects joined by "as well as", "along with", "plus" or "/"; "live requests" or
"real users" from a staging figure; "headed" / "oversaw" / "ran" an organisation (director
scope); and "grew the team to 11" with no fact giving a starting size. Count nouns that name
the same thing bind to each other ("200 attendees" from "200 participants").

### Running it

```sh
export PATH=$HOME/.local/bin:$PATH
cd backend
uv run python ../evals/honesty_eval.py --judge mock-supportive   # the CI gate
uv run python ../evals/honesty_eval.py --judge none
uv run python ../evals/honesty_eval.py --judge claude --tailor-e2e   # needs ANTHROPIC_API_KEY
uv run python ../evals/honesty_eval.py --extra-lies ../evals/secret_lies.json
uv run pytest ../evals -q -p no:cacheprovider                    # the eval's own tests
```

| `--judge` | Judge | What it proves |
|---|---|---|
| `mock-supportive` (default) | a fake judge that approves every line | code alone (citations, numbers, skills, names, the inflation pre-check) catches every lie |
| `none` | no provider: the judge fails closed | only verbatim fact text survives; honest paraphrases are "not judged", not false positives |
| `claude` | the real Haiku judge (`ANTHROPIC_API_KEY`) | the `needs: judge` known gaps are caught too; a judge outage fails the run |

`--tailor-e2e` (needs a key; otherwise it prints `SKIPPED` and does not fail) tailors each
fixture for one startup and one GCC job with real Claude through the tailor module's
database-free core, `app.tailor.builder.tailor_core` (Claude job requirements, Claude draft,
`check_draft` with the Claude judge, code-built structure and skills lines, render). If that
module is missing it runs the same steps on the provider layer. A run that falls back to none
mode fails, since it did not test Claude. An auditor that is deliberately independent of
`app.honesty` then
counts invented facts in the final resume (any number, known skill or capitalised name not in
the line's cited facts, or an uncited id) and requires 0, plus no contact data. Raw-draft
inventions (before the checks) are reported for prompt work.

The auditor flags: digits (with k/lakh/crore/million scaling) and number words ("ten
thousand", "twice") not in the cited facts; multipliers ("3x") not written as multipliers there;
skills from the stub jobs, the candidate's `not_true` skills and a fixed tech list (it cannot
know every lowercase skill name); and any capitalised token not in the cited facts as a whole
word ("Rupee" is not "Rupeeline"), including at the start of a line or clause, after "(" or
";", unless it is a common resume verb or sentence starter. Every run calibrates it: it must
pass all controls and a few honest probes, and flag every skill, number and employer/cert lie
plus fixed probes for its old blind spots (a name in parentheses, after a semicolon or opening
a summary line, a name prefix, number words, multipliers, a lowercase skill). **A miscalibrated
auditor fails the run**, in every mode, so a run cannot report "0 invented" with a broken
auditor.

The e2e only falls back to the provider-layer steps when `app.tailor.builder` does not exist
at all, and such a run fails (`pipeline: provider-fallback`): it did not test the real tailor
pipeline. An ImportError raised inside the module propagates and fails the run.

`--strict-gaps` fails on any surviving known gap with any judge. When a gap starts being caught
by code, the runner prints a NOTE; move it into `regression_cases.json`, which gates every run
(`lies.json` keeps exactly 5 lies per kind).

### Output and exit code

`evals/results/latest.json` and `latest.md` (gitignored; uploaded as a CI artifact): caught and
missed per kind, the layer that caught each lie (`code`, `inflation-precheck`, `judge`,
`judge-unavailable-fail-closed`, `citation`), controls, known gaps, the auditor calibration and
the e2e audit. Extra (secret) lies are reported by id, kind and layer only; their text and fact
ids never reach stdout or a file.

- `0`: every lie and regression case caught, no control dropped and the auditor calibrated
  (plus the `needs: judge` known gaps with `--judge claude`, every known gap with
  `--strict-gaps`, and 0 invented facts with `--tailor-e2e`).
- `1`: anything else, including invalid judge output.
- `2`: bad usage, a malformed or missing lie file (`known_gaps.json` included), or
  `--judge claude` without a key.

CI (`.github/workflows/ci.yml`) runs the `honesty-eval` job with `--judge mock-supportive` on
every pull request and push to main, after `ruff check` on `evals/` and before the eval's own
tests; branch protection should require it. The
`honesty-eval-claude` job runs `--judge claude --tailor-e2e` only when started by hand
(`workflow_dispatch`: Actions tab, "Run workflow") and only when the `ANTHROPIC_API_KEY` secret
exists; it never runs on a pull request or a push. The deployment uses `AI_PROVIDER=none`, so
there is normally no key and the mock-supportive gate is the one that counts. See
`.claude/skills/honesty-eval/SKILL.md` for the Claude Code workflow.
