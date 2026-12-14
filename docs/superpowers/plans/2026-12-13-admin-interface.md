# Admin interface Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Keep the model assignment dialog, report filters and menu transitions steady and simplify the system settings entry.

**Architecture:** Keep route and query changes independent, preserve one report layout while the matching request loads, and isolate each request's result. Use native dialog semantics and the existing navigation authorization service.

**Tech Stack:** React, TypeScript, Vite, Electron, FastAPI local preview.

**Spec:** [.scratch/ai-admin-mvp/spec.md](../../../.scratch/ai-admin-mvp/spec.md)

## Global Constraints

- Deliver this stage on the local HTTPS preview before deploying governance.
- Preserve role enforcement, old settings links, report deep links, and ID disambiguation.

## Review Focus

- Tall assignment content at 375 px keeps the title and close button visible while content scrolls.
- Busy dialog still suppresses Escape and returns focus on close.
- Old direct settings links resolve only for a superadmin.
- An old response superseded by two quick changes cannot replace the newest report.
- Filter changes and back navigation keep the same control instances, and menu switches do not show the previous page's results.

### Task 1 · Model assignment and settings

**Files:** `frontend/admin-web/src/pages/ModelsPage.tsx`, `src/features/AdminV3.tsx`, `src/features/admin-v3.css`, `src/shell/AdminShell.tsx`, `src/shell/navigation.ts`, `tests/{models,shell,mvp}.cjs` (paths relative to `ajazz/ajazz-ai-workbench`; `src` and `tests` under `frontend/admin-web`).

**Interfaces:** Existing `V3Dialog`, model assignment table and both `#/settings` and `#/settings/accounts`.

- [ ] Extend the browser assertions to compare name weight with the roster, scroll a tall fixture at 375 px and check the title and close coordinates, preserve the Escape test, and exercise both settings URLs plus the ordinary role denial.
- [ ] Run the assertions on the baseline and record pre-fix failures.
- [ ] Scope name typography to the employee model table, scroll the dialog body, and render system settings as a single visible menu entry.
- [ ] Rerun the focused browser assertions and preserve complete failure output.

### Task 2 · Stable report switching

**Files:** `src/shell/{AdminShell.tsx,page.ts}`, `src/pages/{UsagePage,CallsPage}.tsx`, `src/features/{WorkspaceFilters.tsx,UsageReport.tsx,workspace.css,usage.css}`, `tests/{usage,shell}.cjs`.

**Interfaces:** `FeaturePageProps.hash` is the router's subscribed hash. `PageOutlet` lives for a `RouteKey`; usage and calls parse current query props on render and request by canonical query. Same-route navigation retains DOM and focus for compatible selectors.

- [ ] Add a delayed/reordered response scenario that verifies the selected IDs, surviving filter nodes and layout coordinates throughout the request, along with browser back and switching to a different menu.
- [ ] Run on the baseline to reproduce the remount.
- [ ] Key the page by route, pass live query props through the outlet, scope completion and expiry to relevant requests, and retain layout space while results update. Keep query parameters, links, pinned time and duplicate name labels.
- [ ] Run Electron full suite and production-base Vite build. Verify the report controls at desktop and 375 px widths.

### Task 3 · Roster search and call log typography

**Files:** `src/{EmployeesPage.tsx,EmployeesPage.css}`, `src/pages/CallsPage.tsx`, `src/features/workspace.css`, `tests/{roster,usage}.cjs`.

- [ ] Check name and partial ID search with authoritative department IDs, duplicate labels, a second page, search+write/readback, reset and 360 px layout.
- [ ] Reuse paginated `loadAllEmployees(signal)` for filtered searches and keep legacy server paging when filters are clear. Scope call log row-header styling to its list, preserving request buttons and column headers.
- [ ] Compare Chromium-computed row text weights and verify that repeated clicks of an active preset and report menu leave query, geometry and requests unchanged.

### Task 4 · Local retest and delivery

- [ ] Compare the complete changes against ticket 24, validate date/model/department/employee switches, and confirm settings and model assignment access in both roles.
- [ ] Run the existing immutable release `prepare`, `switch`, `live` against the integration candidate after its gate passes.
- [ ] Record the exact served build and browser evidence in 24. Provide the local links for the user's acceptance.
