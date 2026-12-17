# AI usage log

One line per Claude session: what I asked, what Claude got right, what I corrected.

| Date | Asked | Claude got right | I corrected |
|---|---|---|---|
| 2026-12-17 | Setup: Claude Code CLI, GitHub/Neon/Vercel/Playwright MCP, repo, plan, CLAUDE.md | Installed tools without sudo; kept secrets out of chat and git | |
| 2026-12-17 | Phase 1 kickoff: git workflow (PR per change, worktrees, delete after merge), Neon dev branch, workflow building fixtures/backend/frontend with independent reviewers | Homebrew not writable: used uv standalone installer; worktree needed its own npm install for neon.ts | |
| 2026-12-17 | Wave 2: AI layer (claude/ollama/none), importers, code honesty checks, rendering, auth and API keys, export/delete, pages | Built behind tests on the fictional fixtures; contact details stripped before AI calls; checked by ruff, pytest, frontend lint/build/test and independent reviewers | |
| 2026-12-17 | Wave 3: interview, tailoring, /app and /api/v1 routes, planted-lie honesty eval in CI, pages | none mode works end to end (fixed questions, original wording); eval and contract tests green; checked by reviewers against CLAUDE.md rules | |
| 2026-12-17 | Wave 4: public /privacy page generated from PRIVACY_FIELDS, README (setup, API, deploy, breach plan), PLAN status | Privacy page data kept in sync with the backend by a test; AI_PROVIDER=none stated for the deployment; checked by lint, build and tests | |
