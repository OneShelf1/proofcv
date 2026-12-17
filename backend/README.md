# ProofCV backend

FastAPI app (Python 3.12, managed with [uv](https://docs.astral.sh/uv/)): import, interview, tailoring,
honesty check, rendering, and the `/api/v1` API. Deploys to Render (see `../render.yaml`); the database
is Neon Postgres, migrated with Alembic.

## Setup

```bash
cd backend
uv sync                 # creates .venv with runtime + dev dependencies from uv.lock
```

Configuration is read from environment variables, then from the repo-root `.env.local` (optional,
gitignored, never committed or printed):

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | Neon pooled URL. `postgres://` / `postgresql://` are rewritten to `postgresql+psycopg://`. |
| `DATABASE_URL_UNPOOLED` | Optional direct URL; Alembic prefers it for migrations. |
| `CORS_ORIGINS` | Comma-separated origins. Default `http://localhost:3000`; an empty value also falls back to it. |
| `AI_PROVIDER` | `claude`, `ollama` or `none` (default). Every feature must work with `none`. |
| `ENCRYPTION_KEY` | Key for contact details and private form answers (optional until those features land). |
| `ANTHROPIC_API_KEY` | Only needed when `AI_PROVIDER=claude`. |

Always develop against the Neon **dev** branch (`NEON_BRANCH=dev` in `.env.local`), never `production`.

## Run

```bash
uv run uvicorn app.main:app --reload
curl localhost:8000/health        # {"status":"ok","version":"0.1.0"}; never touches the database
curl localhost:8000/health/db     # {"status":"ok"}, or 503 {"status":"error"} if the DB is unreachable
```

API docs: <http://localhost:8000/docs>.

## Test and lint

```bash
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
```

Unit tests need no database.

## Migrate

```bash
uv run alembic upgrade head             # apply all migrations
uv run alembic current                  # show the applied revision
uv run alembic check                    # fail if the models and the migrations disagree
uv run alembic revision --autogenerate -m "short description"   # new migration; review it by hand
uv run alembic upgrade head --sql       # print the SQL without connecting
```

Migrations are run by hand (or in CI) before deploying, not by Render at start-up.

## Layout

```
app/main.py        FastAPI app, /health and /health/db, CORS
app/config.py      Settings (pydantic-settings)
app/db/base.py     Declarative base + constraint naming convention
app/db/session.py  Lazy engine and session dependency
app/db/models.py   Tables: users, contacts, sources, facts, profile_versions, resumes,
                   form_answers, api_keys, suggestions, ai_requests
alembic/           Migrations (0001 creates the initial schema)
tests/             pytest suite
```

## Data rules enforced by the schema

- Every user-owned table references `users.id` with `ON DELETE CASCADE`: deleting the user row deletes
  everything (the one-button delete).
- Links between user-owned rows carry `user_id` in a composite FK, so a fact can only cite the same
  user's source (`facts.source_id` is set to NULL when the source is deleted) and a resume only the
  same user's profile version.
- `contacts` and `form_answers` hold only encrypted bytes (`*_enc` columns), never plaintext.
- `sources` keeps extracted text only, never the uploaded file.
- Facts default to `unverified`; `verified_at` is set if and only if the status is `verified`.
- Resumes are immutable (no `updated_at`); a change creates a new resume row. A profile version
  that resumes were built from cannot be deleted on its own (`ON DELETE NO ACTION`); deleting the
  user still removes both.
- `ai_requests` logs usage and cost only: no prompts, responses or personal data.
