# Contracts

The shapes that cross a boundary in ProofCV: between the backend and an AI provider, between ProofCV and
JobPulse, and between ProofCV and API clients such as ApplyPilot. Code on both sides is written and tested
against these files. A change to a field is a contract change: for the public API it needs `/api/v2`.

## The one rule

**Every resume line cites proof.** Every bullet and the summary is `{text, fact_ids}` with at least one fact
id (`minItems: 1`). Code drops any line whose ids are missing, unknown, unverified or rejected before any
other check runs, then runs the code checks and the judge. The summary is the one line that may be absent:
`summary` is `null` when it was dropped (the bullets still passed) or when `AI_PROVIDER=none` (no written
summary). A summary is never invented to fill the slot. A job requirement with no verified fact behind it
goes in `gaps` and never on the resume. Names, employers, titles, dates, degrees and grades are never written
by AI: the template fills them from the database.

## Files

| File | What it is | Produced by | Consumed by |
|---|---|---|---|
| `../openapi.yaml` | ProofCV API v1 (OpenAPI 3.1): 8 operations under `/api/v1`, bearer keys, per-operation scopes in `x-required-scopes`, every response code, ETags, `Retry-After`, fictional examples | backend `api/v1` | ApplyPilot, frontend, contract tests |
| `schemas/extracted_facts.schema.json` | Facts found in one imported source. Each has a `source_quote` that must be an exact span of the source text. No `id` or `status`: code adds them and every fact starts `unverified` | import call (claude-haiku-5-5); code importers fill the same shape | importers, fact bank |
| `schemas/job_requirements.schema.json` | `must_have`, `nice_to_have`, `seniority`, `audience_hint` for one job | job-parsing call, or keyword matching in `AI_PROVIDER=none` | tailoring, keyword coverage |
| `schemas/tailor_output.schema.json` | Draft resume: summary (or `null`) and section bullets as `{text, fact_ids}`, `selected_fact_ids`, draft keyword coverage and gaps | tailoring call (claude-sonnet-5-5); built by code in `AI_PROVIDER=none` | honesty checks, then the stored resume |
| `schemas/judge_output.schema.json` | One verdict per line: `supported` and the `issue` (`stronger_verb`, `bigger_scope`, `vaguer_number`, `unsupported_meaning`, `other`) | honesty judge (claude-haiku-5-5) | honesty checks |
| `schemas/honesty_report.schema.json` | Outcome of the citation check, code checks and judge: `passed`, dropped lines (with `bullet_index` and `fact_ids`), failed `code_checks`, judge verdicts, `checked_at` | backend code (not AI) | stored on every resume; returned by the API and in `422 honesty_check_failed` |
| `schemas/interview_turn.schema.json` | One interview turn: a `question` about one fact, `proposal`s of rewritten or new facts with an `evidence_quote` from the candidate, or `done` | interview call (claude-sonnet-5-5) | interview flow; proposals become unverified facts. Code fills type, organization, title and dates from `replaces_fact_id`, or for a new fact from the turn's `target_fact_id` (required then) |
| `check_contracts.py` | Every check below, in one script and as a pytest test | this repo | CI, backend tests |
| `schemas/job.schema.json` | A JobPulse job (`jp_<slug>` id, company type, cities, experience range, 150 to 400 word description, skills, `open`/`closed`/`expired`). `$defs` hold the list response `{data, next_cursor}` and the 404 body `{"error": "not_found"}` | JobPulse, and the stand-in JobPulse until it exists | `POST /resumes` with `job_id` |

The API's `HonestyReport`, `Bullet`, `KeywordCoverage` and `Gap` schemas match the JSON Schema files above
field for field.

### Indexes

`bullet_index` in judge verdicts, code checks and dropped bullets is the 0-based position of a bullet in the
flattened list of all section bullets **of the tailor draft, before any drops**. The summary is `-1`. It does
not index the stored `Resume.sections`, which hold only the surviving lines; use the index to match a drop
to its code checks and judge verdicts.

### Computed by code, not trusted from AI

- `keyword_coverage` and `gaps` in `tailor_output` are the model's draft. After the honesty checks, code
  recomputes both from `job_requirements` and the candidate's verified skills; the stored resume carries
  the code's values. A keyword is `covered` only if it matches a verified skill and appears on the stored
  resume. In `AI_PROVIDER=none` code builds the whole shape.
- New and replacement facts from the interview get their hard fields (type, organization, title, dates)
  from existing facts in the database, never from the model.

## Conventions

- JSON Schema Draft 2020-12. Every object sets `additionalProperties: false`. Every file has `examples`.
- In `schemas/`, nullable values use `anyOf: [{...}, {"type": "null"}]`. Fact dates are months (`YYYY-MM`); timestamps
  are ISO-8601, always UTC with a `Z` suffix (`format: date-time`, plus a `Z`-anchored pattern outside
  the AI schemas).
- `profile_version` starts at `0` for a new candidate with no verified facts. A resume's `profile_version`
  is at least `1`.
- All example data is fictional. Phone numbers use the unassigned `+91 0…` range; links use
  `example.com` hosts. `check_contracts.py` fails on a dialable Indian mobile number or a
  `linkedin.com`/`github.com` URL in the examples.
- Contact details (name, phone, email, address, links) appear in no AI schema. That is why
  `extracted_facts` has no `link` type: links are parsed and stored apart by code. In the API they are
  returned only in `Profile.contact`, and only to keys with `contact:read`; without that scope the property
  is absent.
- **Redaction for keys without `contact:read`.** Fact strings come from importers and can hold contact values
  (a GitHub URL with the username in `evidence.quote`, the candidate's name in a LinkedIn CSV row). Every
  string field of every fact in `/profile` and `/facts`, `evidence.quote` included, goes through the same
  contact redactor used before AI calls, which replaces them with `[redacted]`. A backend contract test must
  assert that no `Contact` value (name, phone, email, every URL and the username in it) appears anywhere in
  a `/profile` or `/facts` response for a key without `contact:read`.
- `/answers` (notice period, CTC) is private to `answers:read` and never appears on a resume.

## Passing a schema to Claude

The five AI schemas (`extracted_facts`, `job_requirements`, `tailor_output`, `judge_output`,
`interview_turn`) are written so they can go to the Messages API as
`output_config: {format: {type: "json_schema", schema: ...}}`. They use only supported keywords: no
`if`/`then`, no lookaround patterns, `format` limited to `date-time` and `date`, and `minItems` only 0 or 1.

Structured outputs do not support numeric or string-length limits (`minimum`, `maximum`, `minLength`,
`maxLength`). The Python SDK's `client.messages.parse()` already handles this for a Pydantic model passed as
`output_format`: it removes unsupported constraints from the schema it sends and validates them on the
client, so a hand-written stripping helper is not needed on that path. When sending these JSON files
directly through `messages.create(output_config={"format": {"type": "json_schema", "schema": ...}})`,
strip those keys plus `$schema`, `$id`, `title` and `examples` in one helper.

Either way, validate the response against the **full** file with `jsonschema` as well. The SDK validates
only what its schema expresses; rules the subset cannot express (for example, `kind: question` needs a
`question` in `interview_turn`, or a new-fact proposal needs a `target_fact_id`) are listed in each
schema's `description` and are enforced in code.

## Backend rules the contract depends on

- Every error body is an `Error`. Override FastAPI's `RequestValidationError` handler (default body
  `{"detail": [...]}`) to return `422 {"error": "validation_error", "message", "fields": [...]}`, and the
  `HTTPException` / Starlette 404 and 405 handlers and an uncaught-exception handler
  (`500 {"error": "internal_error"}`) to return `Error` too.
- A missing, malformed, unknown or revoked key returns `401` with `WWW-Authenticate: Bearer realm="proofcv"`.
  Use `HTTPBearer(auto_error=False)` and raise the 401 yourself: some FastAPI versions answer a missing
  header with `403 "Not authenticated"`.
- A malformed resume id returns `404 not_found`, like an unknown one; the path parameter has no pattern.
- `POST /resumes` reads and checks the job before any AI call. A request counts toward the 20-per-day limit
  once tailoring starts, whatever the outcome; every request counts toward the 30-per-minute limit.
- ETags: the resume JSON tag never changes; the PDF tag hashes (resume id, contact-record version,
  template/renderer version); the profile tag depends on `profile_version`, whether `contact` is included
  and, if so, the contact-record version.
- `POST /suggestions` records the issuing key's id and name with the suggestion; `from_app` is informational.

## Checking the contracts

`check_contracts.py` runs every check: the OpenAPI document is valid; every JSON Schema is valid Draft
2020-12, has `additionalProperties: false` on every object, and its examples validate; the five AI schemas
use only structured-output keywords; every OpenAPI example (more than 50) validates against its schema
through a `$ref` registry; every operation lists 401, 429 and 500 (and 403 where it needs a scope) with the right headers, and ETag
GETs accept `If-None-Match` and list 304; the OpenAPI schemas that mirror a JSON Schema file have the
same fields; negative tests cover the rules the review found (null summary, `Error` conditionals, UTC
timestamps, `profile_version` 0, no `contact` key, `bullet_index` on drops); and example contact data is
obviously fictional.

```sh
export PATH=$HOME/.local/bin:$PATH
uv run --no-project --with 'jsonschema[format-nongpl]' --with pyyaml --with openapi-spec-validator \
    python contracts/check_contracts.py
# also collected by pytest: pytest contracts/check_contracts.py
```

Quick checks without the script:

```sh
uvx --from openapi-spec-validator openapi-spec-validator openapi.yaml
```
