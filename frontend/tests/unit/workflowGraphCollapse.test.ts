import { describe, expect, it } from "vitest";

import {
  computeEffectiveCollapsed,
  computeHiddenNodeIdsForCollapse,
  defaultCollapsedForStatus,
  findVisibleSelectionFallback,
} from "../../src/features/graph/WorkflowGraph";

describe("workflow graph collapse rules", () => {
  it("uses closed and locked as default collapsed statuses", () => {
    expect(defaultCollapsedForStatus("closed")).toBe(true);
    expect(defaultCollapsedForStatus("locked")).toBe(true);
    expect(defaultCollapsedForStatus("draft")).toBe(false);
    expect(defaultCollapsedForStatus("planned")).toBe(false);
    expect(defaultCollapsedForStatus("running")).toBe(false);
    expect(defaultCollapsedForStatus("blocked")).toBe(false);
    expect(defaultCollapsedForStatus("needs_replan")).toBe(false);
  });

  it("keeps manual override as source of truth", () => {
    expect(computeEffectiveCollapsed("closed", false)).toBe(false);
    expect(computeEffectiveCollapsed("draft", true)).toBe(true);
    expect(computeEffectiveCollapsed("closed", undefined)).toBe(true);
    expect(computeEffectiveCollapsed("planned", undefined)).toBe(false);
  });

  it("hides only descendants of collapsed nodes and keeps siblings visible", () => {
    const roots = ["NODE_ROOT"];
    const childrenById = new Map<string, string[]>([
      ["NODE_ROOT", ["A", "B"]],
      ["A", ["A1", "A2"]],
      ["B", ["B1"]],
      ["A1", []],
      ["A2", []],
      ["B1", []],
    ]);
    const collapsedById = new Map<string, boolean>([
      ["NODE_ROOT", false],
      ["A", true],
      ["B", false],
      ["A1", false],
      ["A2", false],
      ["B1", false],
    ]);

    const hidden = computeHiddenNodeIdsForCollapse(roots, childrenById, collapsedById);

    expect(hidden.has("A1")).toBe(true);
    expect(hidden.has("A2")).toBe(true);
    expect(hidden.has("B")).toBe(false);
    expect(hidden.has("B1")).toBe(false);
  });

  it("falls back to nearest visible ancestor when selected node is hidden", () => {
    const parentById = new Map<string, string | null>([
      ["NODE_ROOT", null],
      ["A", "NODE_ROOT"],
      ["A1", "A"],
      ["A1a", "A1"],
      ["B", "NODE_ROOT"],
    ]);
    const visibleNodeIds = new Set<string>(["NODE_ROOT", "A", "B"]);

    expect(findVisibleSelectionFallback("A1a", visibleNodeIds, parentById)).toBe("A");
    expect(findVisibleSelectionFallback("B", visibleNodeIds, parentById)).toBe("B");
    expect(findVisibleSelectionFallback("MISSING", visibleNodeIds, parentById)).toBe(null);
  });
});

