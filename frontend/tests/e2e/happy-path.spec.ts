import { expect, test } from "@playwright/test";

import { WORKSPACE_ROOT } from "./helpers";

test("happy path: create -> plan -> run -> rollback", async ({ page }) => {
  await page.goto("/");

  await page.getByLabel("Workspace Root").fill(WORKSPACE_ROOT);
  await page.getByRole("button", { name: "Create" }).click();

  const selectedProject = page.locator("label:has-text('Selected Project') select");
  await expect(selectedProject).not.toHaveValue("");

  await page.getByRole("button", { name: "Create Node" }).click();
  await page.getByRole("button", { name: "Plan Gates" }).click();
  await page.getByRole("button", { name: "Run First Gate" }).click();

  const actionLogs = page.locator("section:has(h3:has-text('Action Logs')) pre");
  await expect(actionLogs).toContainText('"gate_status":"PASS"');

  await page.getByRole("button", { name: "Rollback Current Gate" }).click();
  await expect(actionLogs).toContainText('"target_gate_id":"GATE_01"');

  await expect(page.getByTestId("node-detail-panel")).toBeVisible();
});

