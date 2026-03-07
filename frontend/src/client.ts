import type { ProjectSummary, Snapshot, SplitWarning, VersionIndex } from "./contracts";

const API_BASE = (import.meta.env.VITE_API_BASE ?? "http://localhost:8000") as string;

export class ApiError extends Error {
  status: number;
  detail: unknown;

  constructor(status: number, detail: unknown, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

function toErrorMessage(detail: unknown, status: number): string {
  if (typeof detail === "string" && detail.trim().length > 0) {
    return detail;
  }
  if (
    typeof detail === "object" &&
    detail !== null &&
    "reason" in detail &&
    typeof (detail as Record<string, unknown>).reason === "string"
  ) {
    return String((detail as Record<string, unknown>).reason);
  }
  return `Request failed: ${status}`;
}

async function jsonFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {})
    }
  });
  const contentType = response.headers.get("content-type") ?? "";
  const isJson = contentType.includes("application/json");
  let payload: unknown = null;
  if (isJson) {
    payload = await response.json();
  } else {
    payload = await response.text();
  }

  if (!response.ok) {
    let detail: unknown = payload;
    if (
      typeof payload === "object" &&
      payload !== null &&
      "detail" in payload
    ) {
      detail = (payload as Record<string, unknown>).detail;
    }
    throw new ApiError(
      response.status,
      detail,
      toErrorMessage(detail, response.status)
    );
  }

  return payload as T;
}

export const api = {
  async listProjects(): Promise<ProjectSummary[]> {
    const payload = await jsonFetch<{ projects: ProjectSummary[] }>("/v1/projects");
    return payload.projects;
  },
  createProject(input: {
    name: string;
    workspace_root: string;
    original_intent?: string;
    why?: string;
    root_prompt?: string;
    root_context?: Record<string, unknown>;
  }): Promise<{ project_id: string }> {
    return jsonFetch("/v1/projects", {
      method: "POST",
      body: JSON.stringify(input)
    });
  },
  getSnapshot(projectId: string): Promise<Snapshot> {
    return jsonFetch(`/v1/projects/${projectId}/snapshot`);
  },
  createNode(
    projectId: string,
    input: {
      parent_id: string;
      node_type: string;
      goal_parse: Record<string, string>;
      transition_type: "DEEPEN" | "NEW_SCOPE";
      planning_mode: "walking_skeleton" | "slice" | "finish" | null;
    }
  ): Promise<{ node_id: string }> {
    return jsonFetch(`/v1/projects/${projectId}/nodes`, {
      method: "POST",
      body: JSON.stringify(input)
    });
  },
  updateNodePrompt(
    projectId: string,
    nodeId: string,
    prompt: string
  ): Promise<Record<string, unknown>> {
    return jsonFetch(`/v1/projects/${projectId}/nodes/${nodeId}`, {
      method: "PATCH",
      body: JSON.stringify({ prompt })
    });
  },
  splitNode(
    projectId: string,
    nodeId: string,
    mode: "walking_skeleton" | "slice",
    promptOverride?: string,
    confirmed = false
  ): Promise<{
    created_node_ids: string[];
    superseded_node_ids: string[];
    split_source: string;
    split_revision: number;
    split_warnings: SplitWarning[];
  }> {
    return jsonFetch(`/v1/projects/${projectId}/nodes/${nodeId}/split`, {
      method: "POST",
      body: JSON.stringify({
        mode,
        confirmed,
        ...(promptOverride ? { prompt_override: promptOverride } : {})
      })
    });
  },
  planGates(
    projectId: string,
    nodeId: string
  ): Promise<{ gate_plan: Array<{ gate_id: string }>; resolved_reconfirmation_ids?: string[] }> {
    return jsonFetch(`/v1/projects/${projectId}/nodes/${nodeId}/plan-gates`, {
      method: "POST",
      body: JSON.stringify({})
    });
  },
  runGate(projectId: string, nodeId: string, gateId: string, idempotencyKey: string): Promise<Record<string, unknown>> {
    return jsonFetch(`/v1/projects/${projectId}/nodes/${nodeId}/gates/${gateId}/run`, {
      method: "POST",
      headers: {
        "Idempotency-Key": idempotencyKey
      }
    });
  },
  finishNode(
    projectId: string,
    nodeId: string,
    promptOverride?: string
  ): Promise<Record<string, unknown>> {
    return jsonFetch(`/v1/projects/${projectId}/nodes/${nodeId}/finish`, {
      method: "POST",
      body: JSON.stringify({
        ...(promptOverride !== undefined ? { prompt_override: promptOverride } : {})
      })
    });
  },
  closeNode(projectId: string, nodeId: string): Promise<Record<string, unknown>> {
    return jsonFetch(`/v1/projects/${projectId}/nodes/${nodeId}/close`, {
      method: "POST",
      body: JSON.stringify({})
    });
  },
  rollback(projectId: string, targetGateId: string): Promise<Record<string, unknown>> {
    return jsonFetch(`/v1/projects/${projectId}/actions/rollback`, {
      method: "POST",
      body: JSON.stringify({ target_gate_id: targetGateId })
    });
  },
  resetProject(projectId: string): Promise<Record<string, unknown>> {
    return jsonFetch(`/v1/projects/${projectId}/actions/reset`, {
      method: "POST",
      body: JSON.stringify({})
    });
  },
  listVersions(projectId: string): Promise<VersionIndex> {
    return jsonFetch(`/v1/projects/${projectId}/versions`);
  },
  getVersionSnapshot(projectId: string, versionId: string): Promise<Snapshot> {
    return jsonFetch(`/v1/projects/${projectId}/versions/${versionId}/snapshot`);
  },
  restoreVersion(
    projectId: string,
    versionId: string
  ): Promise<{
    restored_from_version_id: string;
    new_active_version_id: string;
    parent_version_id: string;
    snapshot_version: number;
    reconcile_changes_count: number;
  }> {
    return jsonFetch(`/v1/projects/${projectId}/versions/${versionId}/restore`, {
      method: "POST",
      body: JSON.stringify({})
    });
  },
  eventsUrl(projectId: string, fromSeq: number): string {
    return `${API_BASE}/v1/projects/${projectId}/events?from_seq=${fromSeq}`;
  }
};
