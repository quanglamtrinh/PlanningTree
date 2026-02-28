import { expect, test } from "@playwright/test";

import { createNode, createProject, planGates, selectNode, selectProject } from "./helpers";

test("rollback clears reconfirmation/deferred cleanup state", async ({ page, request }) => {
  const projectId = await createProject(request, `rollback-cleanup-${Date.now()}`);

  const impactedNodeId = await createNode(request, projectId, {
    what: "Impacted node",
    why: "ws03 impacted"
  });
  await planGates(request, projectId, impactedNodeId);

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
  await expect(reconfirmationPanel).toContainText("(pending)");

  await page.getByRole("button", { name: "Rollback Current Gate" }).click();

  await expect(reconfirmationPanel).toContainText("No pending or resolved reconfirmations.");
  await expect(page.locator("section:has(h3:has-text('Context Lens'))")).toContainText(
    "Pending reconfirmations: 0"
  );
  await expect(page.locator("section:has(h3:has-text('Context Lens'))")).toContainText(
    "Deferred replans: 0"
  );
});

