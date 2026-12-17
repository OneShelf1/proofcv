# ProofCV

ProofCV turns a candidate's raw career history into one verified profile, then makes a tailored resume per job.
**Every line on every resume points to proof**: a verified fact ID. It is part 3 of a pipeline:
JobPulse (jobs) → ProofCV (profile, resumes) → ApplyPilot (cover letters, applying).

Plan: `docs/PLAN.md`. Assignment rules below are non-negotiable: breaking one caps the grade at 40.

## Rules of the road (never break these)

1. **No invented facts.** A resume line may only reorder, shorten or rephrase confirmed facts. Never add a skill,
   tool, number, employer, title, date, degree, grade or certification. A job requirement the profile lacks goes
   on the **gap list**, never on the resume.
2. **No claim inflation.** "Helped build" never becomes "led"; "team of 4" never becomes "team of 10";
   "familiar with" never becomes "expert in". A stronger verb or bigger number counts as an invented fact.
3. **The candidate confirms every fact.** Extracted facts start `unverified` and are never used on a resume
   until the candidate verifies them.
4. **Claude writes words, code writes facts.** Names, employers, titles, dates, degrees and grades are filled into
   the template from the database. AI output is limited to bullet text and the summary.
5. **Contact details never go to an AI provider.** Name, phone, email, address and links are stored apart
   (encrypted) and added only when the PDF is rendered. Strip them before every AI call; never log them.
6. **Consent and control.** Notice before upload, consent recorded with a timestamp, export everything as JSON,
   delete everything with one button. API keys are scoped, hashed and revocable.
7. **No scraping.** Import only what the candidate provides: their files, their own LinkedIn data export ZIP,
   their own public GitHub via the REST API. Never log in to or scrape LinkedIn, Naukri or any job site.

## Rules for Claude Code while building

- **Test data only.** Use the fictional candidates in `fixtures/`. Never read, query or paste a real
  candidate's profile, including through the Neon MCP server.
- **Never print secrets.** `.env.local` holds Neon credentials; don't cat it, echo it, or paste values into chat,
  code, logs or commits. Secrets live in `.env.local` locally and in Render/Vercel/GitHub secret stores.
- **Tests first** for importers, honesty checks and the API contract. A change to a prompt must keep the
  honesty eval green; never weaken an eval to make it pass.
- **Every change goes through a pull request.** Never commit or push to `main` (branch protection blocks it).
  Work on a branch (e.g. `phase-1/scaffold`), push it, and open a PR for review. The owner approves and merges;
  Claude never merges a PR. Wait for the merge before building on top of a change.
- **One worktree per branch.** The main checkout stays on `main`. Create each branch in its own worktree:
  `git worktree add -b <branch> ../proofcv-worktrees/<branch-with-dashes> main`, then copy the untracked
  `.env.local` and `.neon` into it.
- **Delete branches after merge.** GitHub deletes the remote branch on merge. Then remove the worktree
  (`git worktree remove`), delete the local branch, and `git pull` on `main`.
- **Plan mode before big changes.** Ask before destructive database operations (drop, truncate, delete branch).
- **Use a Neon dev branch** for development, not `production`.
- After each session, add one line to `docs/ai-usage-log.md`: what was asked, what Claude got right, what was
  corrected. Record every invented or inflated fact that was caught.

## Making invention hard (five layers)

1. **Structure:** hard facts come from the database into the template.
2. **Citation:** each bullet is `{text, fact_ids[]}`; a bullet with no ID or an unverified ID is dropped.
3. **Code checks:** every number in a bullet appears in its cited facts; every skill/tool is a verified skill;
   no employer or product name that isn't in a cited fact.
4. **LLM judge:** Haiku compares each bullet with its cited facts and flags stronger verbs, bigger scope,
   vaguer numbers or unsupported meaning.
5. **Eval in CI:** fixed profiles, jobs and planted lies run in GitHub Actions on every pull request; one lie
   getting through fails the build.

## Indian resume conventions

| Topic | Rule |
|---|---|
| Length | 1 page for freshers and under 3 years; 2 pages max for experienced. Render fails if exceeded. |
| Order, fresher | Header, summary, education (degree, college, year, CGPA or %), skills, projects, internships, certifications, achievements (hackathons, coding ranks, positions of responsibility) |
| Order, experienced | Header, summary, skills, experience (newest first), projects, education, certifications. Grades optional after 5 years. |
| Leave off | Photo, date of birth, gender, marital status, religion, father's name, full address, "Declaration", references. Biodata only as private fields for government/PSU forms. |
| Header | Name, city (not full address), +91 phone, email, LinkedIn, GitHub or portfolio |
| Never on the resume | Current CTC, expected CTC, notice period: private form answers, shared only with the `answers:read` scope |
| Format | Single column, standard headings, real text, no layout tables, PDF. Must pass the ATS round-trip. |
| Startups | Lead with projects, GitHub, shipped products, ownership and speed |
| GCCs and MNCs | Use the job's exact skill names where truly held; standard titles; clear dates |

## Stack

| Layer | Choice |
|---|---|
| Backend | `backend/`: Python 3.12, FastAPI, managed with uv; deploys to Render |
| Rendering | RenderCV / Typst → PDF; pypdf for the ATS round-trip |
| Frontend | `frontend/`: Next.js + Tailwind; deploys to Vercel |
| Database | Neon Postgres, project `hidden-wave-19488761`; config in `neon.ts`; migrations with Alembic |
| AI | `AI_PROVIDER` = `claude` (claude-haiku-5-5 for import and judge, claude-sonnet-5-5 for interview and tailoring), `ollama`, or `none` (forms + keyword match, original bullets). Every feature must work with `none`. |

Store extracted facts and resume JSON, not uploaded files or PDFs (re-render PDFs on request).
Resumes are immutable: a change creates a new version.

## Data model (core)

- **Fact:** id, type (role, bullet, skill, education, project, certification, award, language, link), text,
  organization, title, start_date, end_date, metrics (`{value, unit}`), skills, evidence (source + exact quote,
  or "stated in interview on <date>"), status (unverified, verified, rejected), confidence, visibility
  (resume, private), created_at, verified_at.
- **Resume:** id, profile_version, job_ref, audience (startup, gcc, mnc, government), template,
  sections with bullets `{text, fact_ids[]}`, honesty_report, keyword_coverage, gaps, page_count, created_at.

## API (`/api/v1`, Bearer key, stored as hash)

| Endpoint | Scope |
|---|---|
| `GET /profile` (contacts only with `contact:read`) | `profile:read` |
| `GET /facts?type=&skill=` | `profile:read` |
| `POST /resumes` (`job_id` or `job_description`, `audience`, `max_pages`; 422 if honesty fails) | `resumes:write` |
| `GET /resumes/{id}`, `/resumes/{id}/pdf` | `resumes:read` |
| `GET /answers` | `answers:read` |
| `POST /suggestions` (pending until the candidate accepts) | `suggestions:write` |
| `GET /meta` | any |

30 requests/min per key (429 + Retry-After), 20 new resumes/day per key, ISO-8601 UTC dates, no field changes
without `/api/v2`. Spec lives in `openapi.yaml`.

## Layout

```
backend/     FastAPI app, importers, interview, tailor, honesty, render, api/v1, tests
frontend/    Next.js app
fixtures/    3 fictional candidates with messy raw inputs
evals/       planted-lie eval set and runner
docs/        PLAN.md, ai-usage-log.md
neon.ts      Neon project config
```
