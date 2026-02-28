import { fireEvent, render, screen } from "@testing-library/react";
import React from "react";
import { describe, expect, it, vi } from "vitest";

import { ReconfirmationPanel } from "../../src/features/reconfirmation/ReconfirmationPanel";

describe("ReconfirmationPanel", () => {
  it("dispatches select and replan actions for impacted nodes", async () => {
    const onSelectNode = vi.fn();
    const onReplanNode = vi.fn(async () => undefined);

    render(
      <ReconfirmationPanel
        reconfirmations={[
          {
            reconfirmation_id: "pr_1",
            patch_type: "scope_shift",
            source_node_id: "NODE_A",
            source_gate_id: "GATE_01",
            impacted_node_ids: ["NODE_B"],
            status: "pending"
          }
        ]}
        onSelectNode={onSelectNode}
        onReplanNode={onReplanNode}
        planningNodeId={null}
      />
    );

    fireEvent.click(screen.getByText("Select NODE_B"));
    expect(onSelectNode).toHaveBeenCalledWith("NODE_B");

    fireEvent.click(screen.getByTestId("replan-node-NODE_B"));
    expect(onReplanNode).toHaveBeenCalledWith("NODE_B");
  });
});
