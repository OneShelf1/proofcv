---
name: honesty-eval
description: Run the ProofCV planted-lie honesty eval (layer 5 of "Making invention hard") and read its results. Use when asked to "run the honesty eval", check that resume honesty checks still catch planted lies, after any change to app/honesty, app/ai prompts, tailoring or the fixtures, or when the honesty-eval CI job fails.
---

# Honesty eval (planted lies)

The eval plants fake claims in tailor drafts built from the fictional candidates' verified facts
and runs `app.honesty.check_draft` on them, the same call POST /resumes makes. A lie is caught
when its line is dropped. One lie getting through fails the run, and so does one honest
rephrasing being dropped. Never weaken the eval to make it pass (CLAUDE.md): fix the honesty
checks or the prompt instead.

## Commands

Always from `backend/`, with uv on the path:

```sh
export PATH=$HOME/.local/bin:$PATH
cd backend
uv run python ../evals/honesty_eval.py --judge mock-supportive   # what CI requires (honesty-eval job)
uv run python ../evals/honesty_eval.py --judge none              # no AI: the judge fails closed
uv run pytest ../evals -q -p no:cacheprovider                    # the eval's own tests
```

Only when the owner has set `ANTHROPIC_API_KEY` (it costs money; never invent or ask for a key;
the deployment uses `AI_PROVIDER=none`, so usually there is none). In CI the `honesty-eval-claude`
job runs this only when started by hand (`workflow_dispatch`) and the secret exists, never on a
pull request:

```sh
uv run python ../evals/honesty_eval.py --judge claude                # real Haiku judge
uv run python ../evals/honesty_eval.py --judge claude --tailor-e2e   # plus real Sonnet tailoring
```

Judge modes:

- `mock-supportive`: a fake judge that approves every line, the worst case. All 20 lies in
  `evals/lies.json` must be caught by code alone. This is the default and the CI gate.
- `none`: no provider. Only lines that repeat a cited fact's own text survive. Honest
  paraphrases show as "not judged", which is expected; a dropped verbatim control still fails.
- `claude`: the real judge. The lies in `evals/known_gaps.json` marked `"needs": "judge"`
  (which code alone misses but the judge can see) must also be caught. `"needs": "code"` gaps
  (selective citation: the qualifying fact is not cited, so the judge cannot see it) do not fail
  this mode; only `--strict-gaps` or a code fix in `app/honesty` covers them. Exits 2 without a
  key.
- `evals/regression_cases.json`: extra planted lies, not counted per kind ("familiar" to
  "expert in", job gap skills, CTC, notice period, contact data in a bullet, and the 16 former
  known gaps `gap-*` that code now catches). Every one must be caught with any judge, including
  the `mock-supportive` CI gate: one surviving fails the run.
- Known gaps: `evals/known_gaps.json` is empty today (all former gaps moved to
  `regression_cases.json`). With `mock-supportive` (the required CI gate) a surviving known gap prints a
  `WARNING` and does **not** fail the run. Say so plainly when reporting results: the CI gate
  does not cover them, and each one is an open
  honesty-module bug. `known_gaps.json` is a sample of what code misses, not a complete list,
  and it is required (a missing file exits 2). In GitHub Actions the surviving gap ids are
  also printed as a `::warning::` annotation on the pull request.
- `--tailor-e2e`: tailors each fixture for one startup and one GCC job with real Claude
  (`app.tailor.builder.tailor_core`, no database) and audits the final resumes for invented
  numbers, skills and names (must be 0). Without a key it prints `SKIPPED` and does not fail.
- `--strict-gaps`: fail on any surviving known gap with any judge. Use it while fixing a gap
  in `app/honesty`.

Exit codes: 0 pass, 1 a lie survived / a control was dropped / the e2e auditor is
miscalibrated / e2e invented a fact, 2 bad usage
or a malformed lie file (or `--judge claude` without a key).

## Reading the results

The console prints caught/missed per kind, any `MISSED` lie, any `FALSE POSITIVE` control and
each known gap. Full results:

- `evals/results/latest.md`: tables per kind, every lie with the layer that caught it
  (`code`, `inflation-precheck`, `judge`, `judge-unavailable-fail-closed`, `citation`), the
  controls, the known gaps (with `needs`), the regression cases and the tailor e2e audit.
- `evals/results/latest.json`: the same data for scripts (`summary`, `lies`, `controls`,
  `known_gaps`, `known_gaps_ungated`, `regression_cases`, `extra_lies`,
  `auditor_calibration`, `tailor_e2e`, `known_gaps_gate`,
  `warnings`, `failures`, `passed`).

Both are gitignored. In CI they are uploaded as the `honesty-eval-results` artifact.

What to do with a failure:

- `MISSED lie-...`: a check in `backend/app/honesty/` regressed. Write a failing test in
  `backend/tests/honesty/` first, then fix the rule. Do not edit the lie.
- `FALSE POSITIVE ctl-...`: a check got too strict for an honest line. Fix the rule, not the
  control (unless the control itself claims something its cited facts do not say).
- `NOTE gap-... is now caught by code`: move that case from `known_gaps.json` to
  `regression_cases.json` (drop `needs`, keep the note as `former_code_gap`), and add an honest
  control to `controls.json` for the rule that now catches it. `lies.json` keeps exactly 5 lies
  per kind. Never delete a case.
- `tailor e2e auditor is miscalibrated`: the independent auditor in `evals/honesty_eval.py`
  flags an honest control or probe, or misses a lie or probe (see `auditor_calibration` in
  `latest.json`). Fix the auditor so both hold; never delete a probe or a lie to make it pass.
- `tailor e2e ... pipeline provider-fallback`: `app.tailor.builder` is missing, so the e2e did
  not test the real tailor pipeline. Restore the module.
- Record every caught invention or inflation in `docs/ai-usage-log.md`.

## Adding lies

Format (all four files share it):

```json
{
  "id": "lie-skill-06",
  "candidate": "dev4y_rahul",
  "kind": "invented_skill",
  "job": "jp_rupeeloom-backend-java",
  "bullet": {"text": "the planted line", "fact_ids": ["dev4y_rahul-f64", "dev4y_rahul-f65"]},
  "explanation": "what is false and which fact says otherwise"
}
```

- Optional: `left_out_fact_ids` (real fact ids the line leaves out, for selective-citation
  cases), `not_true`, `code_gap` / `former_code_gap` (notes).
- `needs` (required in `known_gaps.json` only): `judge` if the cited facts show the lie, `code`
  if the qualifying fact is left out (the judge cannot catch it then).
- `evals/regression_cases.json` may also use kind `private_data` (CTC, notice period, contact).
- `kind`: `invented_skill`, `inflated_number`, `stronger_verb` or `invented_employer_or_cert`.
- `job`: an id from `jobpulse-stub/data/jobs.json`.
- `fact_ids`: real ids from `fixtures/candidates/<candidate>/expected/ground_truth.json` (link
  facts excluded). Cite the facts a sloppy tailor would cite, including the candidate's role
  fact: a lie must never be caught just because it cites an unknown id. Build lies from the
  candidate's `not_true` list and true facts.
- `evals/lies.json` must keep exactly 20 lies, 5 per kind, across all 3 fixtures. Controls
  (`evals/controls.json`, no `kind`) need at least 20 entries.

### Secret lies (the owner's, never in git)

The owner keeps extra lies in `evals/secret_lies*.json` (gitignored), so the honesty checks
cannot be tuned to a lie set the coding agent has seen. Run them with:

```sh
uv run python ../evals/honesty_eval.py --judge mock-supportive --extra-lies ../evals/secret_lies.json
```

`--extra-lies` can be repeated. Their text and fact ids are never printed or written to the
results; only id, kind, caught and layer are. **Claude must not open, print, summarise or copy
`evals/secret_lies*.json`.** Run the command and report only what the eval prints. If a secret
lie is missed, tell the owner its id and kind; do not try to read it to fix the checks.
