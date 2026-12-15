import type { GatewayTextCallV1 } from "../src/index";

// Synthetic example. The agent asserts the visible model policy but need not know the redaction rules.
export const example = {
  protocol_version: "gateway.v1",
  task_id: "00000000-0000-4000-8000-000000000001",
  call_id: "00000000-0000-4000-8000-000000000002",
  session_ref: "local-session-1",
  model_id: "fixture/employee-chat",
  model_policy_version: "test-2026-01",
  source: "text",
  capability: { text: true, image: false, streaming: true },
  payload: { prompt: "Reply to this synthetic test message." },
} satisfies GatewayTextCallV1;

export const legacyExample = { ...example, redaction_policy_version: "rules-1" } satisfies GatewayTextCallV1;
