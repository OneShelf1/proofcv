# ApplyPilot stub

A minimal stand-in for ApplyPilot, the third app in the JobPulse → ProofCV → ApplyPilot pipeline. The real
ApplyPilot doesn't exist yet. This stub shows how it uses ProofCV in place of its own resume parser: every
resume line and every cover-letter claim points to a fact the candidate has verified.

## Setup

```bash
cd applypilot-stub
uv sync
```

Configuration comes from environment variables:

| Variable | Required | Notes |
|---|---|---|
| `PROOFCV_BASE_URL` | yes | e.g. `http://localhost:8000` (`/api/v1` is added if missing). Must be `https://` unless the host is `localhost`, `127.0.0.1` or `::1`, so the key never travels in cleartext. |
| `PROOFCV_API_KEY` | yes | scopes `profile:read resumes:read resumes:write suggestions:write` |
| `PROOFCV_ANSWERS_KEY` | no | a **separate** key with `answers:read`. Without it, form answers are skipped. Refused if it equals `PROOFCV_API_KEY`. |
| `JOBPULSE_BASE_URL` | no | JobPulse (or `jobpulse-stub/`). Set it together with `JOBPULSE_API_KEY` to read the job's audience and skills. Same https rule. |
| `JOBPULSE_API_KEY` | no | Bearer key for JobPulse |
| `AI_PROVIDER` | no | only `none` (the default) is implemented in the stub |

Keys are sent only as `Authorization: Bearer` headers. They are never printed or written to a draft.

## Usage

```bash
# Audience read from the JobPulse job (company.type):
JOBPULSE_BASE_URL=http://127.0.0.1:8100 JOBPULSE_API_KEY=dev-jobpulse-key \
  uv run applypilot draft --job-id jp_rupeeloom-backend-java

# Without JobPulse, the audience must be given:
uv run applypilot draft --job-id jp_rupeeloom-backend-java --audience gcc --max-pages 2
```

| Option | Meaning |
|---|---|
| `--job-id` | JobPulse job id; must match the contract pattern `^jp_[a-z0-9]+(-[a-z0-9]+)*$` |
| `--audience` | `startup|gcc|mnc|government`. Overrides the job's `company.type`. No default: with neither the flag nor JobPulse, the command exits 2. |
| `--max-pages` | `1|2`, default `1` |
| `--out-dir` | default `<applypilot-stub>/drafts/`, whatever the current directory, because only that folder is git-ignored |
| `--force` | draft again for a job that already has a draft. Without it the command refuses before calling ProofCV, so no daily quota is spent. With it, the previous draft moves to `drafts/<job_id>/history/<created_at>/`. |

## What `draft` does

0. If JobPulse is configured: `GET /api/v1/jobs/{job_id}`. A `closed` or `expired` job stops here (exit 4)
   before ProofCV is called. `company.type` becomes the audience, unless `--audience` overrides it.
   The job's must-have and nice-to-have skills guide step 4.
1. `POST /resumes {job_id, audience, max_pages}`. On a 422 with a honesty report it prints the report and
   stops (exit 3) without writing anything. A 409, or a 422 with error `job_closed` or `job_expired`, exits 4.
   Any other 422 (for example FastAPI request validation) is a plain error showing the validation detail
   (exit 1).
2. `GET /resumes/{id}/pdf` → `drafts/<job_id>/resume.pdf`. The resume id must match `^[A-Za-z0-9_-]+$`
   before it goes into a URL.
3. `GET /facts` (following `next_cursor` if the response is paginated) → `drafts/<job_id>/cover_letter.md`.
   With `AI_PROVIDER=none` the letter is a template plus the verified fact text, verbatim.
   `verify_citations` checks the letter before it is saved.
4. If the resume's `gaps` include a skill, it sends **one** `POST /suggestions` with reason
   `job asked for it`. A gap is `{skill, reason}`, where `skill` is "the requirement as the job states it",
   so it may not be a skill at all. A gap that matches one of the job's listed skills wins. Otherwise the
   first gap that reads like a skill is used: 4 words or fewer, no digits, and no words like years,
   experience, degree, B.Tech or certification. `2+ years backend experience` is never sent. The status is
   recorded exactly as ProofCV returns it, with the HTTP code, and a warning is shown if it isn't `pending`.
   ApplyPilot never adds facts itself: the candidate accepts or rejects the suggestion in ProofCV.
5. Only if `PROOFCV_ANSWERS_KEY` is set: `GET /answers` with that key → `drafts/<job_id>/form_answers.json`.
   The main key is never used for answers. A 401 or 403 here is a warning: answers are optional, so the draft
   goes on without them and the reason is recorded. CTC and notice period never go into the letter or the log.
6. `drafts/<job_id>/application.json` records exactly what was used and sent: resume id, profile version,
   audience and where it came from, PDF ETag and SHA-256, the fact ids the resume cites (`resume_fact_ids`),
   the fact ids the letter cites (`fact_ids_cited`), the letter's SHA-256, the suggestion (id, status, HTTP
   code, or the error), the names (not values) of the form-answer fields, and the archived previous draft.

The read-only calls (PDF, facts, answers) and the citation check all run before the suggestion is posted.
Files are written only when every required step has succeeded. If something fails after the resume was
created, the resume id is printed on stderr, because it already counts toward the 20 resumes/day quota. If
only the suggestion fails, the draft is still written with the error recorded, and the exit code is 5.

**Rate limits.** A 429 is retried up to twice, after `Retry-After` (seconds or an HTTP date). If
`Retry-After` is longer than 60 seconds, as it is for the daily resume quota, there is no retry: the
command stops with the server's value.

## The citation rule

Write one sentence per line, or several on a line. Don't hard-wrap. A sentence about the candidate ends with
its citation, before the final punctuation:

```
Cut report generation time from 40 minutes to 6 minutes by rewriting SQL queries [fact:f_102].
```

Sentences end at `.`, `!`, `?` or `;` followed by a space. A `;` always ends a clause, and so does a `.`
squeezed between a lowercase letter and a capital (`Kubernetes.Built`). Each clause is checked on its own.
Decimals (`3.5`) and names like `Node.js` stay whole.

`verify_citations(letter, facts)` raises `CitationError` (and the letter isn't saved) if a sentence:

- has no citation, unless it is one of the fixed courtesy sentences in `NON_CLAIM_SENTENCES`
  ("Dear Hiring Team,", "Thank you for your time and consideration.", and so on). Any other sentence
  counts as a claim.
- has a citation anywhere but at its end, even if another citation also ends it.
- cites an id that is unknown, or a fact that does not say `status: verified` and `visibility: resume`. It
  fails closed: a fact with no status or no visibility is rejected.
- contains a number the facts it cites don't contain (from text, title, organization, dates, metrics and
  skills; never the evidence quote). Number words count: `ten` is 10, `twelve thousand` is 12000, `1.2 lakh`
  is 120000, `a dozen` is 12. `12,000` and `12000` are the same number.
- contains a capitalised word, or a known skill in lowercase (`kubernetes`, `aws` and so on), that isn't in
  the cited facts' text, organization, title or skills. This covers employers, products and skills, as
  CLAUDE.md layer 3 requires. The first word of a sentence is checked too, so an inflated opening verb
  ("Led" when the fact says "Helped build") is caught. Pronouns and function words ("I", "The") are skipped.

The checker fails closed: a false rejection only means the letter isn't saved. When it passes, it returns the
cited fact ids for `application.json`.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | draft written |
| 1 | ProofCV or JobPulse error (401, 403 with the missing scope, 429, validation 422, other), or the citation check failed |
| 2 | configuration error (missing or unsafe env, bad job id, no audience, answers key equals main key, draft exists without `--force`) |
| 3 | honesty check failed (report printed) |
| 4 | job closed or expired (from JobPulse, or ProofCV's 409/422) |
| 5 | draft written, but the gap suggestion failed (the error is in `application.json`) |

## Tests

```bash
uv run ruff check . && uv run pytest -q
```

The tests mock ProofCV and JobPulse with `respx` and use fictional data only. `tests/test_contracts.py`
validates the fixtures against `contracts/schemas/*.json` (tailor output, honesty report, job), so the tests
use the shapes the backend will send.

## Not yet pinned

`backend/openapi.yaml` did not exist when this stub was written, so a few response shapes are guesses. They
are marked in `client.py`: the `/facts` envelope (a bare list, or `facts`/`items`/`data`) and its pagination
(`next_cursor`, sent back as `cursor`), where a 422 puts its honesty report and error code, and whether facts
carry `status` and `visibility`. The checker needs both and rejects facts without them. Before the phase PR
merges, pin these to `openapi.yaml` and run one end-to-end draft against a local backend on the Neon dev branch.
