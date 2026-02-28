import { expect, test } from "@playwright/test";

import { BACKEND_BASE, createNode, createProject, planGates, selectNode, selectProject } from "./helpers";

test("shows explicit 400 needs_replan banner", async ({ page, request }) => {
  const projectId = await createProject(request, `error-needs-replan-${Date.now()}`);

  const impactedNodeId = await createNode(request, projectId, {
    what: "Impacted node"
  });
  await planGates(request, projectId, impactedNodeId);

  const sourceNodeId = await createNode(request, projectId, {
    what: "Source scope shift",
    simulation_patch_type: "scope_shift",
    simulation_impacted_node_ids: [impactedNodeId]
  });
  await planGates(request, projectId, sourceNodeId);

  await request.post(`${BACKEND_BASE}/v1/projects/${projectId}/nodes/${sourceNodeId}/gates/GATE_01/run`, {
    headers: { "Idempotency-Key": `idem-seed-${Date.now()}` }
  });

  await page.goto("/");
  await selectProject(page, projectId);
  await selectNode(page, impactedNodeId);
  await page.getByRole("button", { name: "Run First Gate" }).click();

  await expect(page.getByTestId("error-banner")).toContainText(
    "Node requires replan. Run Plan Gates first."
  );
});

test("shows loading indicator during delayed run and hides after completion", async ({
  page,
  request
}) => {
  const projectId = await createProject(request, `error-loading-${Date.now()}`);
  const nodeId = await createNode(request, projectId, {
    what: "Slow deterministic run",
    simulation_latency_ms: 1200
  });
  await planGates(request, projectId, nodeId);

  await page.goto("/");
  await selectProject(page, projectId);
  await selectNode(page, nodeId);

  await page.getByRole("button", { name: "Run First Gate" }).click();
  await expect(page.getByTestId("action-loading-run-gate")).toBeVisible();
  await expect(page.getByRole("button", { name: "Running Gate..." })).toBeDisabled();
  await expect(page.getByTestId("action-loading-run-gate")).toBeHidden({ timeout: 10_000 });
});

