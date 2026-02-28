import { describe, expect, it } from "vitest";

import type { NodeRecord } from "../../src/contracts";
import { resolveSelectedNodeId } from "../../src/selection";

const nodes: NodeRecord[] = [
  {
    id: "NODE_A",
    type: "task",
    status: "planned",
    parent_id: "NODE_ROOT",
    children_ids: [],
    transition_type: "DEEPEN",
    planning_mode: "finish",
    depth: 1
  },
  {
    id: "NODE_B",
    type: "task",
    status: "planned",
    parent_id: "NODE_ROOT",
    children_ids: [],
    transition_type: "DEEPEN",
    planning_mode: "finish",
    depth: 1
  }
];

describe("resolveSelectedNodeId", () => {
  it("prefers user-selected node when present", () => {
    expect(resolveSelectedNodeId(nodes, "NODE_B", "NODE_A")).toBe("NODE_B");
  });

  it("falls back to current node when selected node is missing", () => {
    expect(resolveSelectedNodeId(nodes, "NODE_X", "NODE_A")).toBe("NODE_A");
  });

  it("falls back to first node when selected and current are missing", () => {
    expect(resolveSelectedNodeId(nodes, "NODE_X", "NODE_Y")).toBe("NODE_A");
  });
});

