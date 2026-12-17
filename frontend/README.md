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

Only `NEXT_PUBLIC_*` values reach the browser; never put secrets in them. `.env*.local` files are git-ignored.

## Scripts

| Command | What it does |
|---|---|
| `npm run dev` | Dev server on port 3000 |
| `npm run lint` | ESLint |
| `npm run build` | Production build |
| `npm start` | Serve the production build |
