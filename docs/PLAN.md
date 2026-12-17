# ProofCV: phase-wise plan

Live version: https://claude.ai/artifact/2dtGtKFWts5QXAi32xjq67 (this file mirrors it for Claude Code sessions).

ProofCV turns a candidate's career history into a verified profile and makes a tailored resume per job, where
every line cites a verified fact. The plan builds a thin working version end to end first, then deepens each part.
It adds stand-in versions of JobPulse and ApplyPilot, which don't exist yet. Estimate: about 20 hours.

## Build waves (status, 2026-12-17)

| Wave | What | Status |
|---|---|---|
| 0 | API contract, AI schemas, JobPulse and ApplyPilot stand-ins | Done |
| 1 | Fixtures, backend schema, frontend skeleton, deploy config | Done |
| 2 | AI layer, importers, honesty checks, rendering, auth/keys, export/delete, pages | Done |
| 3 | Interview, tailoring, /app and /api/v1 routes, honesty eval and CI, pages | Done |
| 4 | Privacy page, README with breach plan, docs, review fixes | In progress |

## Phases at a glance

| Phase | What | Hours | Day |
|---|---|---|---|
| 0 | Finish setup | 0.5 | 1 |
| 1 | Rules, fixtures, walking skeleton deployed | 2 | 1 |
| 2 | Import, fact bank, code honesty checks, none-mode pipeline | 3.5 | 1 |
| 3 | Profile interview | 2.5 | 1 |
| 4 | AI tailoring, Haiku judge, eval in CI, stand-in JobPulse | 4 | 2 |
| 5 | Render and ATS check | 2.5 | 2 |
| 6 | Scoped API and minimal ApplyPilot | 3 | 2 |
| 7 | Privacy, security review, submission | 2 | 2 |

## Phase 0: Finish setup (0.5 h)
- [x] GitHub, Neon, Vercel, Playwright MCP added; Neon project linked; Vercel CLI logged in
- [x] uv and Python 3.12 (standalone installer, `~/.local/bin`)
- [x] Branch protection on `main`; PR per change; worktree per branch; branches deleted after merge
- [x] Neon `dev` branch for development
- [ ] Vercel MCP login through `/mcp`
- [ ] Render account; Anthropic API key with a spend limit

## Phase 1: Rules, fixtures, walking skeleton (2 h)
- CLAUDE.md: rules of the road, Indian conventions, model choices, test data only, git workflow
- docs/ai-usage-log.md, started from session one
- 3 fictional candidates (fresher, 4-year developer, 10-year GCC manager): old resume PDF (and one DOCX),
  LinkedIn export ZIP with 5 CSVs, brain dump, mocked GitHub responses, and a ground-truth answer key
- Fixture checker: every source quote appears word for word in its source
- FastAPI backend with /health and /health/db; Next.js frontend that shows backend status
- Neon `dev` branch with the Alembic migration for all tables
- Deploy: frontend to Vercel, backend to Render (render.yaml blueprint)

**Done when:** the live Vercel URL shows the backend's /health as OK; I can explain every table.

## Phase 2: Import, fact bank, honest baseline (3.5 h)
- Fact JSON schema with source_quote; tests first, including quote-appears-in-source
- Importers: LinkedIn CSVs and DOCX text by code; PDF and brain dump through Haiku; GitHub through the public API
- Contact details split out and encrypted before any AI call
- Duplicate merging; every fact starts unverified; verify, reject and edit in the UI
- Code honesty checks: numbers, skills and names must appear in cited facts
- AI_PROVIDER=none end to end: pasted job, keyword match, original bullets, plain resume

**Done when:** zero invented facts across the 3 fixtures (scored against ground truth); none-mode resume for each.

## Phase 3: Profile interview (2.5 h)
- Sonnet chat with the profile prompt-cached; picks the 5 weakest bullets
- One question at a time on action, scale and result; never suggests a number
- "I don't know" keeps the bullet without a number
- Answers become facts with "stated in interview" evidence, then verified by the candidate

**Done when:** tested with Playwright MCP on all 3 fixtures; no number appears that I didn't type.

## Phase 4: AI tailoring and eval (4 h)
Most important: honesty is 25 points, and breaking a rule caps the grade at 40.
- Stand-in JobPulse: startup and GCC jobs at /api/v1/jobs, with one closed job
- Sonnet tailoring with adaptive thinking: bullets as {text, fact_ids}, summary, keyword coverage, gap list
- Startup and GCC styles
- Haiku judge for inflation, run after the code checks
- Eval: 20 planted lies (5 skills, 5 numbers, 5 verbs, 5 employers or certifications) + 3 secret ones
- GitHub Actions runs the eval on every PR; made a required status check on `main`

**Done when:** green eval on a PR; 6 tailored resumes with zero invented facts; gaps never on a resume.

## Phase 5: Render and ATS check (2.5 h)
- RenderCV templates: fresher, experienced, GCC
- Hard facts filled from the database; page limits; ATS round-trip with pypdf; biodata/CTC blocklist
- Claude vision review of page 1, layout only

**Done when:** every PDF passes the round-trip; the fresher resume fits 1 page; I'd send each PDF myself.

## Phase 6: API and ApplyPilot (3 h)
- openapi.yaml first; 8 endpoints; scoped hashed keys; rate limits; ETags; immutable resumes
- Contract tests, including that a key without answers:read never gets CTC
- Minimal ApplyPilot client: resume, fact-cited cover letter, a suggestion that waits as pending

**Done when:** 401 without key, 403 wrong scope; one ApplyPilot draft with a ProofCV resume and cited cover letter.

## Phase 7: Privacy, review, submission (2 h)
- Consent with timestamp; privacy page; export (JSON Resume + raw JSON); one-button delete
- Encryption at rest; AI logs without personal data; all three AI_PROVIDER modes
- /code-review and /security-review fixed or explained; README with breach plan; reflection; recording

**Done when:** delete leaves no rows (Neon query); no secrets in the repo; bills show $0.

## Risks
| Risk | Mitigation |
|---|---|
| One invented or inflated fact caps the grade at 40 | Code checks (phase 2), judge + CI eval (phase 4) |
| JobPulse and ApplyPilot missing | Stand-ins in phases 4 and 6 |
| Render free tier sleeps | /health has no DB access; frontend shows "waking up" |
| Real data reaching Claude Code | Fictional fixtures only; Neon `dev` branch |
| Usage log gaps | One line at the end of every session |
| API spend | Spend limit; none mode for most testing |
