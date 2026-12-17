# ProofCV frontend

Next.js + Tailwind: upload and consent, profile editor, interview chat, tailoring, API key settings.
Deploys to Vercel. Scaffolded in phase 1.

Stack: Next.js (App Router, `src/` dir), TypeScript, Tailwind CSS, ESLint, npm.

## Run locally

```bash
cd frontend
npm install
cp .env.example .env.local   # then edit if the backend is not on localhost:8000
npm run dev                  # http://localhost:3000
```

The home page shows a backend status badge. It calls `${NEXT_PUBLIC_API_URL}/health`
(default `http://localhost:8000`) and shows "Backend: OK (version)", "Backend: waking up…"
(the Render free tier takes about a minute to start from cold) or "Backend: unreachable"
after 70 seconds.

## Environment

| Variable | Default | Purpose |
|---|---|---|
| `NEXT_PUBLIC_API_URL` | `http://localhost:8000` | Base URL of the FastAPI backend. Inlined at build time, so set it in Vercel before building. |
| `NEXT_PUBLIC_API_MOCK` | on in `next dev`, off in production builds | `1` serves the private `/app` API from an in-browser mock with fictional data (from `fixtures/candidates/dev4y_rahul`); `0` calls `NEXT_PUBLIC_API_URL`. Unset, a production build never uses the mock, so a deploy that forgets the variable cannot serve a fake backend. A demo deploy sets `1` explicitly. |
| `NEXT_PUBLIC_MOCK_AI_PROVIDER` | `claude` | Mock mode only: the AI mode `GET /app/meta` reports and the mock interview and tailoring follow (`claude`, `ollama` or `none`). `none` shows the no-AI flows: fixed interview question, the candidate writes the new bullet; tailoring uses facts word for word, no summary, no judge. |

### Mock mode or the real API

The switch is `NEXT_PUBLIC_API_MOCK`, read at build time (restart `npm run dev` after changing it):

```bash
# Demo: the in-browser mock, fictional data, nothing leaves the tab
NEXT_PUBLIC_API_MOCK=1 npm run dev

# Real backend: every /app call goes to NEXT_PUBLIC_API_URL with the session's Bearer token
NEXT_PUBLIC_API_MOCK=0 NEXT_PUBLIC_API_URL=http://localhost:8000 npm run dev
```

Or put both lines in `.env.local` (see `.env.example`). With `0` the yellow "Demo mode" banner disappears. The
backend must serve the `/app` routes of `contracts/app-openapi.yaml` and allow the frontend's origin in CORS with
the `Authorization` header (no cookies are sent: `credentials: "omit"`). It must also send
`Access-Control-Expose-Headers: Content-Disposition, ETag`: the request is cross-origin, so without it the browser
hides those headers, and the PDF download falls back to the name `resume-<id>.pdf` (ETag is for later caching). On Vercel, set both variables in the
project settings before building; a production build with the variable unset calls the real API.

Only `NEXT_PUBLIC_*` values reach the browser; never put secrets in them. `.env*.local` files are git-ignored.

## Scripts

| Command | What it does |
|---|---|
| `npm run dev` | Dev server on port 3000 |
| `npm run lint` | ESLint |
| `npm run build` | Production build |
| `npm start` | Serve the production build |
| `npm run gen:api` | Regenerate `src/lib/api/schema.d.ts` from `contracts/app-openapi.yaml` (openapi-typescript) |
| `npm run gen:mock` | Regenerate the mock seeds `src/lib/api/mock/rahul.json` (fictional fixture candidate) and `jobs.json` (fictional JobPulse stand-in) |
| `npm test` | `node --test`: the client's requests and every mock response checked against `contracts/app-openapi.yaml` (ajv), the honesty rules of the mock interview and tailoring (claude and none modes), the interview's accept / edit / verify sequence against a fake that verifies on accept like the backend (including failing calls), and unit tests of the fact, interview and tailor helpers (no browser, no network) |
| `npm run typecheck` | `tsc --noEmit`, including `src/lib/api/client.typecheck.ts`, which fails if the client drifts from the contract |

## Pages

`/login`, `/signup`, and behind the session: `/import` (consent notice, then the four sources), `/profile` (fact
bank), `/settings` (API keys, private form answers, suggestions, export, delete everything), and:

- `/interview`: the 5 vaguest verified bullets (no number, vague verb, no result), then one question at a time with
  an answer box, "I don't know" and "Skip this bullet"; "Bullet n of 5" and the bullets queue beside it. A proposal
  card shows before and after, the candidate's own words as evidence, and "No number added" when there is none.
  "Accept and verify" accepts the proposal (a new unverified fact) and verifies it, which retires the old bullet;
  "Edit" lets the candidate reword it first but blocks any number not in their answers; "Keep original" rejects
  it. With AI off (`none`) the candidate writes the new bullet and it is proposed word for word.
- Interview Edit / "Write your new bullet": the candidate's own version is never sent through proposal accept,
  because the backend verifies on accept and would put the unapproved proposal text on the profile. It is added
  as a new fact (`POST /app/facts`, evidence "stated in interview on <date>: <answers>"), verified, then the old
  bullet is rejected and the proposal closed. Numbers not in the answers are blocked in the browser only; the
  tailor's number and skill checks still guard every resume.
- `/tailor`: JobPulse jobs (`GET /app/jobs`, searchable, "Load more") or a pasted description; audience and max
  pages; the resume preview where every line carries fact-id chips (hover, focus or tap shows the cited fact);
  the honesty report (checks, judge, dropped lines with reasons); must-have keyword coverage; the gaps card with
  "Add a true fact" (`/profile#add-fact`); Download PDF (rendered on request); and the list of earlier versions,
  which never change. A `422 honesty_check_failed` shows the report and says nothing was stored.

Mock mode: "Log in" with any email and a 10+ character password opens the sample candidate; "Sign up" starts an
empty account to try consent and imports. Imports return the sample candidate's facts whatever file is chosen.
The sample candidate has one earlier resume; tailoring drafts one inflated line on purpose ("Led a team of 4 ...",
against a fact that says "helped build") so the honesty report shows a dropped bullet. Tailoring from the empty
account shows the `422` honesty failure. The mock's honesty results are scripted, not detected: its judge verdict
for that planted line is hard-coded (`src/lib/api/mock/tailor.ts`), so the mock shows that the UI displays a
dropped line, not that the backend's checks catch one (that is the job of `evals/` and the backend tests). Jobs come from the fictional JobPulse stand-in (`jobpulse-stub/data`).

## Privacy in the browser

- The session token lives in memory and `sessionStorage` (this tab only), never `localStorage`, a cookie or a URL.
- Logout and account deletion do a full page load, so pages Next.js keeps alive for back/forward lose their data.
- Contact details and usernames only ever travel in request bodies; nothing logs request or response data.
