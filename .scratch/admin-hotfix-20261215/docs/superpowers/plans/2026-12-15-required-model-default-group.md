# Required model catalog and first-login group implementation plan

> **For agentic workers:** Use `executing-plans` to implement this plan task by task. The user asked to implement directly without further questions. No commit or production operation is part of the current local implementation.

**Goal:** Show the twelve requested models in the admin catalog and let the administrator choose a subset, save it as the first-login default group, and reload the saved selection.

**Architecture:** Keep the full upstream catalog for existing employee/department authorization and historical model references. Add a required-model projection to the admin catalog, resolving each requested name to exactly one upstream ID; missing or ambiguous routes remain visible but cannot be selected. Reuse the existing revisioned default-group write, immutable membership snapshot, and independent readback.

**Tech Stack:** Existing Python/FastAPI/Pydantic backend and React/TypeScript admin frontend; pytest and Electron Chromium tests.

**Spec:** User requests in this session on 2026-12-15: expose twelve mandatory models; image-generation names end in `-生图`; choose a subset in the admin UI and save it as the first-login default group. No preselection by the implementation.

## Global constraints

- Required names, in order: `claude-sonnet-5`, `claude-sonnet-5-5`, `deepseek-v4.1-flash`, `glm-5.3-flash`, `gpt-6.1-sol`, `gpt-6.1-terra`, `gpt-6.2-sol`, `gpt-6-astra`, `gpt-image-2.6-sunburst`, `gpt-image-2.6-flare`, `MiniMax-M4`, `gemini-nano-banana-3`.
- `gpt-6.2-sol` is an explicitly disclosed spelling assumption for the user's `gp -6.2-sol`; production identity is unverified. Never map `deepseek-4.1-flash` to `deepseek-v4.1-flash` or change case.
- Display image suffixes for the two `gpt-image` models and `gemini-nano-banana-3`; persist original upstream IDs without display suffixes.
- Model visibility is not an employee grant. Preserve existing employee/default state on reads and deployment. Only an explicit administrator save updates the default.
- Keep the existing hotfix changes. Do not change the employee client, database schema, usage worker or production configuration. Prior credential-bearing production work remains paused.
- No required model may be silently omitted or advertised as connected when absent upstream.

## Review focus

- Two providers expose the same bare name: show ambiguity and reject selection unless a full ID is configured (Task 1).
- Missing, case-changed, and lookalike IDs: retain twelve rows, disable unresolved choices, and reject forged writes (Tasks 1–2).
- Old grants/defaults contain models outside the twelve: keep stored/readable values and preserve employee effective access (Task 1).
- Filtering, refresh, reload and concurrent writes: preserve exact selected IDs, require explicit save, and confirm with GET (Task 2).
- A complete UI fixture does not prove production connectivity: keep local test evidence and a fail-closed completeness command separate from deployment claims (Task 3).

### Task 1: Required catalog projection and write validation

**Files:**
- Create `ajazz/ajazz-ai-workbench/backend/app/ajazz_admin/services/model_catalog.py`.
- Modify `backend/app/ajazz_admin/{contracts/model_access.py,services/model_access.py,api/routes/models.py}` under the same application root.
- Modify `backend/app/ajazz_workbench/config.py`.
- Test `backend/tests/test_required_model_catalog.py`, `backend/tests/test_admin_models.py`, and existing `test_first_login_model_group.py`.

**Interfaces:**
- `required_model_catalog(model_ids, configured=None)` returns entries with `name`, exact `model_id | None`, and `status` (`available`, `missing`, `ambiguous`). `None` means the twelve-name default; nonempty overrides pin individual routes, never replace the twelve names. The exact model name is the part after the first provider separator, and selectable IDs follow the group write length limit. An empty override permits the existing generic catalog for other deployments/tests but does not pass the release gate.
- `AdminCatalog` preserves `items` and `writes_enabled`, adds `required_models` (null for unrestricted catalog).
- `AdminModelAccess.catalog()` returns the full public catalog and the required projection. The first-login write validates selected IDs against the projection as well as upstream. Employee/department calculations continue using the full upstream set.

- [ ] Add failing pure projection tests with all twelve exact names, missing DeepSeek, legacy-only IDs, case differences and duplicate providers.
- [ ] Add integration tests for exact-ID save/reload, rejection outside the list, rejection via an existing group, unchanged prior employee/default state, and disabling the default when routes are missing.
- [ ] Implement projection, configuration validation and API wiring without new storage or migration.
- [ ] Run the focused pytest suite against disposable loopback PostgreSQL/Redis and run Ruff on changed Python sources.

### Task 2: Twelve-choice UI and explicit group saving

**Files:**
- Modify `frontend/admin-web/src/api/modelAccess.ts`.
- Modify `frontend/admin-web/src/features/{FirstLoginDefaultEditor.tsx,modelName.ts}`.
- Modify `frontend/admin-web/src/pages/ModelsPage.tsx`.
- Test `frontend/admin-web/tests/required-models.cjs` and existing model/telemetry scenarios.

**Interfaces:**
- Decode and validate the optional required projection, including ID membership and status consistency.
- Catalog/default editor use the server projection when present; legacy servers retain existing behavior.
- Render all required rows; unresolved rows have an explicit status and disabled checkbox. Search uses canonical names, labels and exact full IDs.
- Keep exact model spelling in labels; append `-生图` only for image-generation names.

- [ ] Add failing browser tests for twelve choices and three image labels, selection across filters, explicit save/GET/reload, missing/ambiguous choices and no automatic write.
- [ ] Implement the projection consumer and refresh control using existing components; preserve prior out-of-list default membership until an explicit edit.
- [ ] Run `npm test --workspace @ajazz/admin-web` and build with `/admin/` base.

### Task 3: Release completeness check and independent QA

**Files:**
- Add a credential-free CLI entry to `model_catalog.py` accepting a sanitized upstream catalog JSON file (no network or secrets).
- Document the expected list, explicit full-ID override and release gate in `backend/README.md`.

- [ ] Check a complete twelve-model sanitized catalog exits zero and emits exact provider-to-model monitor mapping; a missing/ambiguous catalog exits nonzero and identifies the public model names.
- [ ] Observe the actual built admin UI in a disposable browser session; verify twelve options, subset save, readback and reload. Use a fresh QA reader with synthetic data.
- [ ] Review the new diff; fix confirmed defects and rerun affected checks.
- [ ] Record local verification and remaining production catalog/binding gap. No release or real-model success claim without live evidence.
