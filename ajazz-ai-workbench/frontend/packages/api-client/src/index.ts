import type {
  AdminBootstrap,
  HealthStatus,
  WorkbenchBootstrap,
} from "@ajazz/contracts";

export function createApiClient(baseUrl = "http://localhost:8000") {
  const base = baseUrl.replace(/\/$/, "");

  async function get<T>(path: string): Promise<T> {
    const response = await fetch(`${base}${path}`, {
      credentials: "include",
      headers: { Accept: "application/json" },
    });
    if (!response.ok) {
      throw new Error(`API ${response.status} ${response.statusText}`);
    }
    return (await response.json()) as T;
  }

  return {
    getWorkbenchBootstrap: () => get<WorkbenchBootstrap>("/api/v1/bootstrap/workbench"),
    getAdminBootstrap: () => get<AdminBootstrap>("/api/v1/bootstrap/admin"),
    getLiveHealth: () => get<HealthStatus>("/api/v1/health/live"),
  };
}
