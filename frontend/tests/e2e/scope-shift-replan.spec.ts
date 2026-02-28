import { expect, test } from "@playwright/test";

import { createNode, createProject, planGates, selectNode, selectProject } from "./helpers";

test("scope_shift triggers needs_replan and reconfirmation can be resolved from panel", async ({
  page,
  request
}) => {
  const projectId = await createProject(request, `scope-shift-${Date.now()}`);

  const impactedNodeId = await createNode(request, projectId, {
    what: "Impacted node",
    why: "ws03 impacted"
  });
  await planGates(request, projectId, impactedNodeId);

  const passiveNodeId = await createNode(request, projectId, {
    what: "Passive sibling",
    why: "ws03 passive"
  });
  await planGates(request, projectId, passiveNodeId);

  const sourceNodeId = await createNode(request, projectId, {
    what: "Source scope shift",
    why: "ws03 source",
    simulation_patch_type: "scope_shift",
    simulation_impacted_node_ids: [impactedNodeId]
  });
  await planGates(request, projectId, sourceNodeId);

  await page.goto("/");
  await selectProject(page, projectId);
  await selectNode(page, sourceNodeId);

  await page.getByRole("button", { name: "Run First Gate" }).click();

  const reconfirmationPanel = page.getByTestId("reconfirmation-panel");
  await expect(reconfirmationPanel).toContainText(impactedNodeId);
  await expect(reconfirmationPanel).toContainText("(pending)");

  await page.getByTestId(`replan-node-${impactedNodeId}`).click();

  await expect(reconfirmationPanel).toContainText("(resolved)");
  const detailPanel = page.getByTestId("node-detail-panel");
  await expect(detailPanel).toContainText(`Node ID: ${impactedNodeId}`);
  await expect(detailPanel).toContainText("Status: planned");
});

