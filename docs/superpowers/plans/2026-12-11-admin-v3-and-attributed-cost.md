# Admin V3 and Attributed Cost Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Match the four requested management pages to V3 and report per-call USD estimates by employee and department.

**Architecture:** React renders the V3 layouts with existing API data. Workbench stores immutable estimates in its existing call projection, which the authorized admin APIs aggregate. Production diagnosis is read-only and independent.

**Tech Stack:** React/Vite, FastAPI, SQLAlchemy, Redis, PostgreSQL, Alembic.

**Spec:** `$HOME/orca/new-api/ai-admin-workspace-prototype-v3.html`; user-approved attribution rules recorded in `AGENT.md`.

## Global Constraints

- Reproduce V3 only for the four requested management destinations, preserving real data and supported mutations. Label unsupported controls instead of using demo records or optimistic fake writes.
- Preserve the existing department ceiling. V3 diagrams that imply broader rights do not change inference authorization.
- Employee and department totals are internal estimates in USD, not supplier settlement. Snapshot applicable rates and version, do not retroactively price old rows, and expose coverage separately.
- Do not commit, push, migrate production, publish the management entry, or change Nginx/SSH configuration. Use the existing approved console or authenticated SSH for production reads.

## Review Focus

- A model group saved by real API remains visible and assignable after switching tabs.
- Gateway capability gaps never give a success toast; Skill preview excludes withdrawn versions and unconnected admin list invents no user.
- A confirmed zero estimate remains distinct from an unpriced call; pre-dispatch rejections are excluded from the coverage denominator.
- Calling before and after a transfer assigns department totals to the department at call time; the employee sum includes both.
- A replay or rate update cannot change an already fixed amount.

### Task 1: V3 frontend

**Files:** `frontend/admin-web/src/pages/{ModelsPage,GatewayPage,SkillsPage,AdminAccountsPage}.tsx`, `src/shell/{navigation,AdminShell}.tsx`, scoped CSS and `tests/`.

- [ ] Pin V3 segment labels, default views and form/table semantics in browser checks.
- [ ] Render exact tokens, tab order, cards and dialogs. Bind existing supported actions and mark unsupported controls explicitly.
- [ ] Run `npm test` and `npm run build`; navigate the four routes in the live local HTTPS preview at desktop and phone widths.

### Task 2: Attributed cost

**Files:** `backend/app/ajazz_workbench` call capture/projection, `backend/migrations/versions` and tests; `backend/app/ajazz_admin` usage APIs; `frontend/admin-web/src/{api/usage.ts,pages/UsagePage.tsx,pages/CallsPage.tsx}`.

- [ ] Test the formula `(input_tokens × input_usd_per_million + output_tokens × output_usd_per_million) / 1_000_000` using exact decimal arithmetic and versioned, server-configured prices effective at event start.
- [ ] Store the estimate and price version alongside the call in PostgreSQL. Keep legacy rows unknown and keep retries/replay idempotent.
- [ ] Add `cost_usd` (decimal string or null) and `unpriced_calls` (count or null) to totals and group rows, and `cost_usd` and `price_version` (nullable) to call responses. Group by the original employee/department keys with existing filtering.
- [ ] Render real amounts and coverage with existing drill-downs, preserving `0` versus unavailable. Run backend and frontend gates on isolated resources.

### Task 3: Server check and handoff

**Files:** workspace-root `AGENT.md`.

- [ ] Compare public HTTP responses, effective Nginx config and backend loopback responses when authorized access is available.
- [ ] Record observed status, access blocker and billing decision without credentials or guesses represented as facts.
