import path from "node:path";
import { fileURLToPath } from "node:url";

import type { APIRequestContext, Page } from "@playwright/test";

export const BACKEND_BASE = "http://127.0.0.1:18000";
const currentDir = path.dirname(fileURLToPath(import.meta.url));
export const WORKSPACE_ROOT = path.resolve(currentDir, "..", "..", "..");

export async function createProject(
  request: APIRequestContext,
  name: string
): Promise<string> {
  const response = await request.post(`${BACKEND_BASE}/v1/projects`, {
    data: {
      name,
      workspace_root: WORKSPACE_ROOT,
      original_intent: "e2e",
      why: "ws03"
    }
  });
  const payload = (await response.json()) as { project_id: string };
  return payload.project_id;
}

export async function createNode(
  request: APIRequestContext,
  projectId: string,
  goalParse: Record<string, unknown>,
  parentId = "NODE_ROOT"
): Promise<string> {
  const response = await request.post(`${BACKEND_BASE}/v1/projects/${projectId}/nodes`, {
    data: {
      parent_id: parentId,
      node_type: "task",
      goal_parse: goalParse,
      transition_type: "DEEPEN",
      planning_mode: "finish"
    }
  });
  const payload = (await response.json()) as { node_id: string };
  return payload.node_id;
}

export async function planGates(
  request: APIRequestContext,
  projectId: string,
  nodeId: string
): Promise<void> {
  await request.post(`${BACKEND_BASE}/v1/projects/${projectId}/nodes/${nodeId}/plan-gates`, {
    data: {}
  });
}

export async function selectProject(page: Page, projectId: string): Promise<void> {
  await page.selectOption("label:has-text('Selected Project') select", { value: projectId });
}

export async function selectNode(page: Page, nodeId: string): Promise<void> {
  await page.selectOption("label:has-text('Selected Node') select", { value: nodeId });
}
