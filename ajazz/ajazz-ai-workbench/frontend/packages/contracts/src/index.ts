export type ProductArea = "workbench" | "admin";

export type ConnectionState = "checking" | "connected" | "demo" | "offline";

export interface WorkbenchBootstrap {
  product: "workbench";
  app_name: string;
  environment: string;
  gateway_contract_version: string;
  model_policy: {
    source: string;
    status: string;
    provider_credentials_issued: boolean;
  };
}

export interface AdminBootstrap {
  product: "admin";
  app_name: string;
  environment: string;
  gateway_contract_version: string;
  production_connections_enabled: boolean;
}

export interface HealthStatus {
  status: string;
}

/** Text admission at POST /api/workbench/gateway/calls. Only explicit processed text travels. */
export interface GatewayTextCallV1 {
  protocol_version?: "gateway.v1";
  task_id: string;
  call_id: string;
  session_ref: string;
  model_id: string;
  model_policy_version: string;
  /** Optional compatibility assertion, never a choice of rules. Omit to use the effective policy. */
  redaction_policy_version?: string | null;
  source: "text";
  capability: { text?: true; image?: false; streaming?: boolean };
  payload: { prompt: string; processed_context?: string | null };
  department_id?: string | null; // Ignored: only the authoritative roster decides.
}

export interface AgentRequest {
  id: string;
  type: "ping" | "get_status" | "prepare_task";
  payload?: {
    source?: "text" | "file" | "public-web" | "staff-bot";
    has_local_context?: boolean;
  };
}

export interface AgentResponse {
  id: string;
  ok: boolean;
  type: AgentRequest["type"];
  result?: Record<string, unknown>;
  error?: string;
}

export interface DesktopEmployee {
  id: string;
  name: string;
  department: string;
  workspaceId?: string;
  assigned?: string[];
}

export type DesktopLoginState =
  | { status: "idle" | "waiting" | "cancelled" | "timeout" | "denied" | "error" }
  | { status: "authenticated"; employee: DesktopEmployee };

export type DesktopDisplayState = DesktopLoginState & { locked: boolean; notice: string; configured?: boolean };
export interface DesktopLoginBridge {
  getState(): Promise<DesktopDisplayState>;
  login(): Promise<void>;
  cancel(): Promise<void>;
  enter(): Promise<void>;
  logout(): Promise<void>;
  onChange(listener: (state: DesktopDisplayState) => void): () => void;
}
