# JobPulse stub

A stand-in for the JobPulse jobs API (the real JobPulse app, assignment 2, does not exist yet).
ProofCV reads jobs from it to tailor resumes and build gap lists. It serves 8 fixed postings from
`data/jobs.json` with the same JSON contract the real service will use.

**All companies, jobs, URLs and advertisement numbers are fictional.** `source_url` values use the
reserved `.example` domain. Any resemblance to a real organisation is a coincidence.

## Run locally

```bash
export PATH=$HOME/.local/bin:$PATH
cd jobpulse-stub
uv sync
JOBPULSE_ENV=dev uv run uvicorn app.main:app --reload --port 8100
curl -H "Authorization: Bearer dev-jobpulse-key" "http://127.0.0.1:8100/api/v1/jobs?status=open"
```

Tests and lint: `uv run ruff check . && uv run pytest -q`

## Auth

Every `/api/v1` route needs `Authorization: Bearer <key>`. Valid keys come from
`JOBPULSE_API_KEYS` (comma-separated), compared in constant time. The built-in key
`dev-jobpulse-key` works **only** when `JOBPULSE_ENV=dev` and `JOBPULSE_API_KEYS` is unset.
With no keys configured every request gets 401 (fail closed). Missing or wrong key:
`401 {"error": "unauthorized"}` with `WWW-Authenticate: Bearer`.

## Endpoints

| Method and path | Notes |
|---|---|
| `GET /health` | No auth. `{"status": "ok"}` |
| `GET /api/v1/jobs` | `{"data": [job, ...], "next_cursor": null}`, newest first |
| `GET /api/v1/jobs/{id}` | One job, or `404 {"error": "not_found"}` |

Query parameters on `/api/v1/jobs`, all optional and combinable:

- `status`: `open`, `closed` or `expired`
- `audience`: `startup`, `gcc`, `mnc` or `government` (matches `company.type`)
- `q`: case-insensitive text search over title, company, cities, description and skills;
  every word must match

An unknown `status` or `audience` value returns `422 {"error": "invalid_request", "fields": [...]}`.

## Job shape

```json
{
  "id": "jp_<slug>",
  "title": "string",
  "company": {"name": "string", "type": "startup|gcc|mnc|government", "city": "string"},
  "location": {"cities": ["string"], "remote": "onsite|hybrid|remote"},
  "experience_years": {"min": 0, "max": 0},
  "description": "plain text, 150-400 words",
  "must_have_skills": ["string"],
  "nice_to_have_skills": ["string"],
  "posted_at": "2026-12-12T05:30:00Z",
  "status": "open|closed|expired",
  "source_url": "https://..."
}
```

## The 8 jobs

| id | Type | City | Exp | Status | Fits |
|---|---|---|---|---|---|
| `jp_nimbuspatra-sde1-fullstack` | startup | Bengaluru | 0-1 | open | fresher (React/Node or Python) |
| `jp_rupeeloom-backend-java` | startup | Pune | 3-6 | open | ~4-year Java/Spring developer |
| `jp_khetisetu-founding-engineer` | startup | Bengaluru | 3-8 | **closed** | founding-engineer style |
| `jp_veridian-engineering-manager` | gcc | Hyderabad | 9-14 | open | ~10-year engineering manager |
| `jp_nordhavn-senior-backend` | gcc | Bengaluru | 5-9 | open | Java/Spring/Kafka/Kubernetes |
| `jp_altmark-graduate-engineer-trainee` | gcc | Chennai | 0-1 | open | 2026 graduate |
| `jp_indravani-devops-engineer` | mnc | Pune, Hyderabad, Noida | 4-8 | open | DevOps (gap-heavy for most) |
| `jp_bdgcl-assistant-manager-it` | government | New Delhi | 2-5 | **expired** | PSU-style advertisement |

Several jobs ask for skills the fixture candidates are not expected to have (Kafka, Kubernetes,
Terraform, Azure, GIS, German A1, CERT-In audits and so on), so ProofCV's gap lists have
something to show.

## Deploy

The root `render.yaml` defines it: a free Render web service named
`jobpulse-stub` with `rootDir: jobpulse-stub` and health check `/health`. Set `JOBPULSE_API_KEYS`
in the Render dashboard; never set `JOBPULSE_ENV=dev` there.
