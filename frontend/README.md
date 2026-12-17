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
| `NEXT_PUBLIC_MOCK_AI_PROVIDER` | `claude` | Mock mode only: the AI mode `GET /app/meta` reports (`claude`, `ollama` or `none`), to try each consent wording. |

Only `NEXT_PUBLIC_*` values reach the browser; never put secrets in them. `.env*.local` files are git-ignored.

## Scripts

| Command | What it does |
|---|---|
| `npm run dev` | Dev server on port 3000 |
| `npm run lint` | ESLint |
| `npm run build` | Production build |
| `npm start` | Serve the production build |
| `npm run gen:api` | Regenerate `src/lib/api/schema.d.ts` from `contracts/app-openapi.yaml` (openapi-typescript) |
| `npm run gen:mock` | Regenerate the mock seed `src/lib/api/mock/rahul.json` from the fictional fixture |
| `npm test` | `node --test`: the client's requests and every mock response checked against `contracts/app-openapi.yaml` (ajv), plus unit tests of the fact helpers (no browser, no network) |
| `npm run typecheck` | `tsc --noEmit`, including `src/lib/api/client.typecheck.ts`, which fails if the client drifts from the contract |

## Pages

`/login`, `/signup`, and behind the session: `/import` (consent notice, then the four sources), `/profile` (fact
bank), `/settings` (API keys, private form answers, suggestions, export, delete everything). `/interview` and
`/tailor` are placeholders until wave 3.

Mock mode: "Log in" with any email and a 10+ character password opens the sample candidate; "Sign up" starts an
empty account to try consent and imports. Imports return the sample candidate's facts whatever file is chosen.

## Privacy in the browser

- The session token lives in memory and `sessionStorage` (this tab only), never `localStorage`, a cookie or a URL.
- Logout and account deletion do a full page load, so pages Next.js keeps alive for back/forward lose their data.
- Contact details and usernames only ever travel in request bodies; nothing logs request or response data.
