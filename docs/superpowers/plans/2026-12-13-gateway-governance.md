# Gateway governance Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Apply saved AJAZZ enterprise governance to real employee inference and expose self-contained management and local test flows.

**Architecture:** Keep an enterprise revision and bounded governance events in the same durable Redis instance used for model access and admission. Admin writes use revision compare-and-set; inference prepares against a snapshot and validates that revision when reserving the call. Use the same text evaluator for the management test and both employee routes. Share transport policy through `magpie_client()`.

**Tech Stack:** FastAPI, Pydantic, Redis Lua, HTTPX, React/Electron, isolated Magpie.

**Spec:** [.scratch/ai-admin-mvp/gateway-governance.md](../../../.scratch/ai-admin-mvp/gateway-governance.md)

## Global Constraints

- Start preview integration after the interface candidate is delivered. Use existing enterprise authentication and CSRF conventions.
- Existing department masks, call budgets, token receipts, canonical model IDs and public request/response formats continue to apply.
- Use local synthetic text and upstream failures. Keep Magpie routing read-only; no unverified provider switches.

## Review Focus

- Loading a legacy enterprise with no policy must retain deployed defaults.
- Changing a policy between payload preparation and reservation cannot dispatch stale text.
- Escaped tool arguments, native tool history and `gateway.v1` text must reach the same evaluator.
- A fault after connection or an already-started SSE must settle once with no replay.
- Concurrent saves, uploading invalid documents, and stale test results must not overwrite or misrepresent the effective policy.

### Task 1 · Persistence, validation and administration

**Files:** Add `backend/app/ajazz_workbench/contracts/gateway_governance.py`, `repositories/gateway_governance.py`, `gateway_governance.py` (paths under `backend/app/ajazz_workbench/`). Extend `backend/app/ajazz_admin/api/routes/admin_gateway.py`. Add `backend/tests/test_admin_gateway_governance.py`.

**Interfaces:** `GovernancePolicy` stores `revision`, `redaction`, `glossary`, and `protection`. `redaction` has `enabled`, `fields` (`message`, `system`, `tool`), `kinds` (`email`, `phone`, `identity`, `bank_card`, `secret`, `ipv4`), and `replacement`. `protection` has `requests_per_minute`, `timeout_seconds` and `connect_retries`. `read_policy(redis, enterprise_id) -> GovernancePolicy`; revision 0 means no enterprise override. `policy_key(enterprise_id)` is the hash key read by admission. The revision field is `revision` and the policy body is `policy`. `apply_text(policy, field, text) -> GovernanceResult` returns `disposition` (`passed`, `masked`, `blocked`), `preview` (string or `None`) and `hit_count`. Policy updates contain `expected_revision` and exactly one of `redaction` or `protection`.

- [ ] Test `GET /api/admin/gateway/policy`, group updates by `PUT /api/admin/gateway/policy`, `PUT /api/admin/gateway/glossary`, `POST /api/admin/gateway/test`, `GET /api/admin/gateway/governance-events`. Assert authorized reads and valid-origin+CSRF writes for both roles, 401 for employees, 409 for obsolete `expected_revision`, atomic policy/event save, no raw text in events, invalid encoding/length/CSV rejection, and true empty event feed.
- [ ] Implement Redis read + atomic write and append using existing access architecture. Use no TTL for saved policies; bound event history to recent 1,000 records. Return revision plus redaction/protection configuration and glossary `{name,count,enabled}`. A missing glossary is `null`. Group updates preserve the other group. Glossary payload has `expected_revision` and `action` (`replace`, `enable`, `disable`, `remove`), plus name/content/format/enable fields for replacement. Test payload has `field`, `text`, `expected_revision`. Return `revision`, `disposition`, `hit_count`, and `preview` (omitted for blocked text). Records expose `action`, `actor`, `revision`, `outcome` and time only, along with test hit count.
- [ ] Prove failing saving or invalid version never changes reads. Run the API tests against test Redis, using fixtures from `test_admin_models.py` as applicable.

### Task 2 · Enforce at employee admission and dispatch

**Files:** `backend/app/ajazz_workbench/{gateway_calls,hermes_chat,model_policy,magpie_stream}.py`, `backend/app/ajazz_workbench/api/routes/employee_inference.py`. Tests in `backend/tests/test_{gateway_calls,employee_chat_replay,usage_capture,gateway_stream}.py`.

**Interfaces:** `read_policy`, `policy_key`, `apply_text` from task 1. `ReservedCall` carries `GovernancePolicy`; its transport values are used for outbound employee requests only. Add enterprise policy revision and employee RPM to `_RESERVE` once per admission. Apply fields `message`, `system`, `tool` consistently.

- [ ] Test configured native and `gateway.v1` payloads reaching identical decisions for identical text, including decoded nested arguments and system messages, and zero POST for a blocked term. Race the admission check against a saved revision and assert zero dispatch. Assert baseline literals and budget still enforced with no enterprise row.
- [ ] Apply policy at shared admission using the real native request body callback and current gateway payload builder. Existing authorizations, department policy and data constraints still run. `_RESERVE` compares revision, enforces shared employee 60-second limit, and counts an admitted call atomically with existing counters.
- [ ] Test one shared employee bucket across the two paths and separate employees/buckets. Test HTTPX actual connection retry at transport seam, no retry for status or mid-stream failures, and timeout applies to all dispatch forms. Verify one quota reservation and ledger record.
- [ ] Pass selected protection settings through `ReservedCall`. HTTPX retries only initial connection errors. Explicit overrides apply to native, gateway SSE and buffered employee dispatch. Preserve legacy defaults in each path when unset. Keep catalog and monitor profiles separate.

### Task 3 · Wire interface and verify preview

**Files:** `frontend/admin-web/src/pages/GatewayPage.tsx`, add `src/api/gatewayGovernance.ts`, `tests/telemetry.cjs`, `tests/mvp.cjs` if needed. Update ticket 25 and acceptance evidence.

- [ ] Assert each form can save and return a revision, stale updates show recovery, synthetic test agrees with configured masks/block, upload can replace/disable/enable/remove, records reflect actual operations, and routes remain read-only. Test 401 abort and narrow view.
- [ ] Implement controls on the existing page and use `adminRequest`, route cancellation and CSRF. Present scoped connection retry and exact active policy. Keep unsupported cross-provider switch visibly unavailable while route contract is unverified.
- [ ] Run immutable release gates, use synthetic local proofs on both inference routes, inspect results against shared usage, verify preview restart persistence and perform local switch after checks. Record exact version and unresolved upstream contract separately from completed controls.
