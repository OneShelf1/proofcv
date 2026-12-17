# ProofCV

ProofCV turns a candidate's raw career history (old resume, LinkedIn data export, GitHub, notes) into one
**verified profile**, then makes a tailored resume per job. **Every line on every resume points to proof**: a
verified fact ID. It is part 3 of a pipeline: JobPulse (jobs) → ProofCV (profile, resumes) → ApplyPilot (cover
letters, applying). Stand-ins for JobPulse (`jobpulse-stub/`) and ApplyPilot (`applypilot-stub/`) live in this repo.

All data in this repo (`fixtures/`) is fictional.

## Making invention hard: five honesty layers

1. **Structure:** names, employers, titles, dates, degrees and grades come from the database into the template.
   AI output is limited to bullet text and the summary.
2. **Citation:** each bullet is `{text, fact_ids[]}`; a bullet with no ID or an unverified ID is dropped.
   Facts start `unverified`; only facts the candidate verified reach a resume.
3. **Code checks:** every number in a bullet appears in its cited facts; every skill/tool is a verified skill;
   no employer or product name that isn't in a cited fact.
4. **LLM judge:** compares each bullet with its cited facts and flags stronger verbs, bigger scope, vaguer
   numbers or unsupported meaning (off in `none` mode, where nothing is reworded).
5. **Eval in CI:** fixed profiles, jobs and planted lies run on every pull request; one lie getting through fails
   the build (`evals/honesty_eval.py`).

A job requirement the profile lacks goes on the **gap list**, never on the resume.

## Indian resume conventions

- Length: 1 page for freshers and under 3 years; 2 pages max for experienced (render fails if exceeded).
- Fresher order: header, summary, education (degree, college, year, CGPA or %), skills, projects, internships,
  certifications, achievements. Experienced: header, summary, skills, experience (newest first), projects,
  education, certifications.
- Header: name, city (not full address), +91 phone, email, LinkedIn, GitHub or portfolio.
- Left off: photo, date of birth, gender, marital status, religion, father's name, full address,
  "Declaration", references.
- Current CTC, expected CTC and notice period are private form answers, never on the resume, readable only with
  the `answers:read` scope.
- Single column, standard headings, real text, PDF that passes an ATS text round-trip (pypdf).
- Startup style leads with projects and shipped work; GCC/MNC style uses the job's exact skill names where truly held.

## Architecture

```mermaid
flowchart LR
  subgraph Candidate
    B[Browser]
  end
  subgraph Vercel
    FE[Next.js frontend]
  end
  subgraph Render
    API[FastAPI backend<br/>/app session API<br/>/api/v1 public API]
    JP[jobpulse-stub]
  end
  DB[(Neon Postgres<br/>facts, resumes,<br/>encrypted contacts)]
  AI[AI provider<br/>claude / ollama / none]
  AP[ApplyPilot stub]

  B --> FE --> API
  API --> DB
  API -- "redacted text only<br/>(never contact data)" --> AI
  API -- "job descriptions" --> JP
  AP -- "Bearer key, scoped" --> API
```

Backend modules (`backend/app/`): `importers` (PDF, DOCX, LinkedIn ZIP, GitHub, notes), `interview`, `tailor`,
`honesty` (code checks + judge), `render` (Typst PDF + ATS round-trip), `security` (encryption, hashed keys,
scopes), `privacy` (export, delete, field notice), `web` (`/app`), `api` (`/api/v1`).

## Local setup

Prerequisites: Python 3.12 via [uv](https://docs.astral.sh/uv/), Node 20+.

```sh
export PATH=$HOME/.local/bin:$PATH

# Backend (http://localhost:8000)
cd backend
uv sync
uv run alembic upgrade head        # against the Neon dev branch
uv run uvicorn app.main:app --reload

# JobPulse stand-in (http://localhost:8100)
cd jobpulse-stub
JOBPULSE_ENV=dev uv run uvicorn app.main:app --reload --port 8100

# Frontend (http://localhost:3000)
cd frontend
cp .env.example .env.local         # NEXT_PUBLIC_API_MOCK=1 runs with fictional in-browser data
npm install
npm run dev
```

Environment variables (set in the repo-root `.env.local`, never committed; values not shown here):

| Variable | Purpose |
|---|---|
| `DATABASE_URL`, `DATABASE_URL_UNPOOLED` | Neon connection strings (use the **dev** branch, never `production`) |
| `ENCRYPTION_KEY` | Fernet key for contact details and private form answers |
| `JWT_SECRET` | Signs browser sessions |
| `CORS_ORIGINS` | Allowed frontend origins |
| `AI_PROVIDER` | `none` (default), `claude` or `ollama` |
| `ANTHROPIC_API_KEY` | Only for `AI_PROVIDER=claude` |
| `OLLAMA_BASE_URL`, `OLLAMA_MODEL` | Only for `AI_PROVIDER=ollama` |
| `JOBPULSE_BASE_URL`, `JOBPULSE_API_KEY` | Where to fetch jobs |
| `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_API_MOCK` | Frontend: backend URL, mock mode |

Neon dev branch: create one with `neon checkout dev` (non-default branches expire after 7 days, see `neon.ts`)
and put its connection string in `.env.local`.

## Tests and evals

```sh
cd backend && uv run ruff check . && uv run pytest -q -m "not db"   # add the db tests with a dev DATABASE_URL
cd backend && uv run python ../evals/honesty_eval.py --judge mock-supportive   # planted-lie eval (CI gate)
cd backend && uv run python ../evals/import_score.py --provider none          # importer accuracy
cd jobpulse-stub && uv run ruff check . && uv run pytest -q
cd frontend && npm run lint && npm run build && npm test
```

GitHub Actions (`.github/workflows/ci.yml`) runs all of these on every pull request.

## AI_PROVIDER modes

| Mode | Import | Interview | Tailoring | Judge |
|---|---|---|---|---|
| `claude` | Haiku extracts draft facts from redacted text | Sonnet asks one question at a time | Sonnet rephrases verified facts with citations | Haiku |
| `ollama` | Local model, same flow | Local model | Local model | Local model |
| `none` | Code only: LinkedIn and GitHub become draft facts; PDF/DOCX/notes text is kept and you add facts by form | Fixed questions; you write the new bullet yourself | Keyword match picks and orders verified facts in their **original wording** | Not needed (nothing is reworded); code checks still run |

**The deployed instance runs with `AI_PROVIDER=none`: no data is sent to any AI provider.** Every feature works in
this mode. When AI is enabled, contact details (name, phone, email, city, links) are still never sent: they are
stripped before every AI call and added only when the PDF is rendered.

## Public API

Base path `/api/v1`, `Authorization: Bearer <key>`. Keys are created in Settings, shown once, stored as a SHA-256
hash, scoped, and revocable. Spec: `openapi.yaml`.

| Endpoint | Scope |
|---|---|
| `GET /profile` (contact details only with `contact:read`) | `profile:read` |
| `GET /facts?type=&skill=` | `profile:read` |
| `POST /resumes` (422 if honesty checks fail) | `resumes:write` |
| `GET /resumes/{id}`, `GET /resumes/{id}/pdf` | `resumes:read` |
| `GET /answers` (CTC, notice period) | `answers:read` |
| `POST /suggestions` (pending until the candidate accepts) | `suggestions:write` |
| `GET /meta` | any key |

Limits: 30 requests/min per key (429 + `Retry-After`), 20 new resumes per UTC day per key.

```sh
# The key below is fake.
curl -s http://localhost:8000/api/v1/facts?type=skill \
  -H "Authorization: Bearer pcv_live_FAKEKEYFAKEKEYFAKEKEYFAKEKEY000"

curl -s -X POST http://localhost:8000/api/v1/resumes \
  -H "Authorization: Bearer pcv_live_FAKEKEYFAKEKEYFAKEKEYFAKEKEY000" \
  -H "Content-Type: application/json" \
  -d '{"job_description": "Backend developer, Python, FastAPI, PostgreSQL", "audience": "startup", "max_pages": 1}'
```

## Deployment

- **Backend and jobpulse-stub: Render**, from the `render.yaml` blueprint. Secrets (`DATABASE_URL`,
  `ENCRYPTION_KEY`, `CORS_ORIGINS`, `JOBPULSE_API_KEYS`) are `sync: false`: set them in the Render
  dashboard. `JWT_SECRET` is not in the blueprint yet: add it in the dashboard too. `AI_PROVIDER=none`.
- **Frontend: Vercel**, root `frontend/`, with `NEXT_PUBLIC_API_URL` set to the Render URL and
  `NEXT_PUBLIC_API_MOCK=0`.
- **Database: Neon** `production` branch. Migrate before deploying a schema change:
  `DATABASE_URL=<production url> uv run alembic upgrade head` from `backend/` (check first with
  `uv run alembic upgrade head --sql`). Never point development at `production`.

Privacy notice: `/privacy` on the frontend, generated from `backend/app/privacy/notice.py`.

## Breach plan

1. **Detect.** Watch Render and Neon logs for unusual errors, auth failures and query volume; API key
   `last_used_at` for keys used from unexpected places; GitHub secret scanning alerts; reports from users.
2. **Contain** (within hours):
   - Rotate `ENCRYPTION_KEY` (re-encrypt contact and answer columns with the new key), `JWT_SECRET` (logs every
     user out) and the Neon database password; update Render/Vercel secrets and redeploy.
   - Revoke all API keys (set `revoked_at` on every row); users create new ones.
   - If a third-party key leaked (e.g. an AI provider key, if one exists), revoke it at the provider.
   - Take the service offline if the hole is not yet understood.
3. **Assess.** Work out which users and which fields were exposed (`/privacy` lists what each table holds and
   whether it is encrypted).
4. **Notify.** Inform each affected user and the **Data Protection Board of India** as required by the DPDP Act,
   2023 and its Rules: without delay on becoming aware, with a detailed report to the Board within 72 hours
   (nature, extent, timing, likely impact, steps taken, and what users can do).
5. **Post-mortem.** Within a week: timeline, root cause, fix, test that would have caught it; record it in the repo.

## Limitations

- Coursework project, single operator; no formal SLA, DPO or audit.
- The deployed instance uses `AI_PROVIDER=none`, so imports of PDF/DOCX/notes need facts entered by form, and
  tailoring reorders but does not rephrase.
- The LLM judge (layer 4) is not active in `none` mode; layers 1-3 and the CI eval still apply.
- Fact extraction and rendering are tested on three fictional candidates only.
- JobPulse and ApplyPilot are stand-ins.
- Render's free plan sleeps when idle; the first request can take tens of seconds.
- Key rotation for `ENCRYPTION_KEY` needs a manual re-encryption step.
