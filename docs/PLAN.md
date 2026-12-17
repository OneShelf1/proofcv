# ProofCV: phase-wise plan

About 17 hours in all. Phases 1–4 = day one, 5–7 = day two (or 1 week at 2–3 h/day).
Each phase ends with a **Done when** check that I (the human) run, not Claude.
Log every session in `docs/ai-usage-log.md`.

---

## Phase 0: Setup (before coding)
- [x] Claude Code CLI installed
- [x] GitHub repo `OneShelf1/proofcv` (public, for free Actions)
- [x] MCP servers added: GitHub (connected), Neon, Vercel, Playwright
- [ ] Log in to Neon and Vercel MCP (`/mcp`)
- [ ] Python 3.12 via `uv` (`brew install uv && uv python install 3.12`)
- [ ] Accounts: Neon, Render, Vercel, Anthropic Console (API key + **spend limit**)

---

## Phase 1: Plan and scaffold (1.5 h)
**Build**
- `CLAUDE.md`: rules of the road, Indian resume conventions, AI model choices
- `docs/ai-usage-log.md`
- 3 fictional candidates in `fixtures/candidates/`:
  - fresher (B.Tech, CGPA, projects, internship, hackathon)
  - 4-year developer (startup + service company, vague bullets)
  - 10-year GCC manager (multiple roles, certifications, conflicting dates)
  - each with: old resume PDF (+ one DOCX), LinkedIn export ZIP (5 CSVs), brain dump text
- `backend/`: FastAPI + `/health`; `frontend/`: Next.js + Tailwind
- Neon database (via Neon MCP) + Alembic migrations for all tables

**Done when:** I can explain every table; fixtures look realistically messy; `/health` returns OK.

---

## Phase 2: Import raw history (2.5 h)
**Build**
- JSON schema for an extracted fact, with `source_quote`
- Tests first, from the 3 fixtures: every `source_quote` appears word for word in its source
- Importers:
  - PDF → Claude (Haiku), PDF input + structured output
  - DOCX → text by code → Claude
  - LinkedIn ZIP → **code only** (CSV parsing, no AI)
  - GitHub → public REST API, repos/languages, no login
  - Brain dump → Claude
- Contact details stripped **before** any AI call, stored encrypted in `contacts`
- Duplicate merging across sources (same role from PDF + LinkedIn)
- All facts saved as `unverified`

**Done when:** per fixture, count missed / invented / bad-quote facts → zero invented.

---

## Phase 3: Profile interview (2.5 h)
**Build**
- Chat UI + backend loop (Sonnet), profile prompt-cached across turns
- Claude picks the 5 weakest bullets, asks **one question at a time** (action, scale, result)
- Never suggests a number; "I don't know" → bullet without a number
- Answers become facts with evidence "stated in interview on <date>"
- One-click verify / reject / edit for each fact

**Done when:** tested with Playwright MCP on all 3 fixtures; no number appears that I didn't type;
5 vague bullets became specific per fixture.

---

## Phase 4: Tailor and honesty check (3 h): most important
**Build**
- Input: JobPulse `job_id` or pasted job description
- Job extraction: must-have / nice-to-have skills
- Tailoring (Sonnet, adaptive thinking): pick + order verified facts, rephrase,
  2–3 line summary; output bullets as `{text, fact_ids[]}`, keyword coverage, gap list
- Audience styles: startup (projects, GitHub first) vs GCC/MNC (exact skill names, standard titles)
- Honesty check:
  1. drop bullets with no / unverified fact IDs
  2. code rules: numbers, skills, employer/product names must be in cited facts
  3. Haiku judge: stronger verb, bigger scope, vaguer number, unsupported meaning
- Eval: 20 planted lies (5 skills, 5 numbers, 5 verbs, 5 employers/certs)
- `.github/workflows/eval.yml`: runs on every PR, fails if any lie gets through
- `AI_PROVIDER=none` path: keyword match + original bullets unchanged

**Done when:** my own 3 secret lies tested; each fixture tailored for 1 startup + 1 GCC job;
zero invented facts across all 6; gaps never on the resume.

---

## Phase 5: Render and ATS check (2.5 h)
**Build**
- RenderCV / Typst templates: fresher, experienced, GCC
- Hard facts (names, dates, titles, degrees, grades) filled from the database, not from Claude
- Page limits: 1 page fresher / < 3 years, 2 pages max otherwise
- ATS round-trip: render → pypdf text → every bullet, date, heading back in order
- Blocklist check: no photo, DOB, gender, CTC, notice period, full address, "Declaration"
- Claude vision review of a page-1 screenshot (layout only)

**Done when:** every PDF passes round-trip; fresher fits 1 page; I'd send each PDF myself.

---

## Phase 6: API and ApplyPilot (3 h)
**Build**
- `openapi.yaml` first, then endpoints:
  `/profile`, `/facts`, `POST /resumes`, `/resumes/{id}`, `/resumes/{id}/pdf`,
  `/answers`, `POST /suggestions`, `/meta`
- Scoped keys (hash stored), settings page to create / scope / revoke
- Rate limits: 30/min per key (429 + Retry-After), 20 new resumes/day per key
- ETags, immutable resume versions, ISO-8601 UTC dates
- JobPulse client: fetch job, refuse closed/expired
- Contract tests from the spec; test that no `answers:read` → no CTC
- ApplyPilot: replace resume parser with a ProofCV client; cover letter cites fact IDs
- Suggestions land as pending, never as facts

**Done when:** 401 without key, 403 wrong scope; one ApplyPilot draft with ProofCV resume
and fact-cited cover letter.

> Blocker check: JobPulse and ApplyPilot must exist. If not, build a stub JobPulse API
> and a minimal ApplyPilot client to prove the integration.

---

## Phase 7: Ship it (2 h)
**Build**
- Deploy: frontend on Vercel, backend on Render, DB on Neon (all free tier)
- Login, privacy notice + consent with timestamp before first upload
- Privacy page: every stored field, why, how to delete
- Export as JSON Resume and raw JSON; delete-everything button
- Encryption at rest for contacts and form answers; AI request logs without personal data
- All 3 `AI_PROVIDER` modes working
- `/code-review` and `/security-review`, fix or explain findings
- Eval as a Claude Code skill (one command)
- README: setup, breach plan

**Done when:** delete removes every row (prove with a Neon query); no contact details in AI logs;
no secrets in repo; runs end to end with `AI_PROVIDER=none`; bills show $0.

---

## Submission
- [ ] Public URL + fictional test login
- [ ] API base URL, `openapi.yaml`, scoped test key
- [ ] Repo with README, CLAUDE.md, privacy note, setup steps
- [ ] AI usage log + best / worst prompt
- [ ] 3 fixtures: raw inputs, verified profile, 2 tailored resumes each with honesty reports
- [ ] Eval results (20 + 3 secret lies) + link to a GitHub Actions run
- [ ] ApplyPilot draft with ProofCV resume and fact-cited cover letter
- [ ] 3-minute screen recording
- [ ] One-page reflection (hours, API cost, where Claude tried to inflate)

## Stretch (pick 1–2)
- Read-only ProofCV MCP server for Claude Desktop
- Hindi / regional-language brain dump with original text as evidence
- Fresher boost mode
