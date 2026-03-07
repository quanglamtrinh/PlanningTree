import { fireEvent, render, screen, within } from "@testing-library/react";
import React from "react";
import { describe, expect, it, vi } from "vitest";

vi.mock("reactflow", async () => {
  const ReactModule = await import("react");
  return {
    __esModule: true,
    default: ({
      nodes,
      nodeTypes,
      children,
      onNodeClick
    }: {
      nodes: Array<{ id: string; type: string; data: unknown }>;
      nodeTypes: Record<string, React.ComponentType<unknown>>;
      children?: React.ReactNode;
      onNodeClick?: (event: unknown, node: { id: string }) => void;
    }) => (
      <div data-testid="mock-reactflow">
        {nodes.map((node) => {
          const NodeComponent = nodeTypes[node.type];
          return (
            <div
              key={node.id}
              data-testid={`rf-node-${node.id}`}
              onClick={() => onNodeClick?.({}, { id: node.id })}
            >
              <NodeComponent
                id={node.id}
                data={node.data}
                selected={false}
                dragging={false}
                xPos={0}
                yPos={0}
                zIndex={0}
                isConnectable={false}
                type={node.type}
              />
            </div>
          );
        })}
        {children}
      </div>
    ),
    Background: () => null,
    Controls: () => null,
    Handle: () => null,
    Panel: ({ children }: { children?: React.ReactNode }) => <div>{children}</div>,
    Position: { Left: "left", Right: "right" },
    MarkerType: { ArrowClosed: "arrow" },
    useNodesInitialized: () => true,
    useReactFlow: () => ({ fitView: vi.fn() }),
  };
});

import type { NodeRecord, Snapshot } from "../../src/contracts";
import { NodeInfoPanel, WorkflowGraph } from "../../src/features/graph/WorkflowGraph";

function buildNode(
  id: string,
  status: string,
  prompt: string,
  options?: Partial<NodeRecord>
): NodeRecord {
  return {
    id,
    type: "task",
    status,
    parent_id: "NODE_ROOT",
    children_ids: [],
    transition_type: "DEEPEN",
    planning_mode: "finish",
    prompt,
    goal_parse: { what: prompt },
    depth: id === "NODE_ROOT" ? 0 : 1,
    gate_plan: [],
    is_superseded: false,
    references: [],
    ...options,
  };
}

function buildSnapshot(nodeRegistry: NodeRecord[]): Snapshot {
  return {
    project: {
      project_id: "proj_test",
      name: "Test",
      workspace_root: "C:/repo",
      created_at: "2026-03-05T00:00:00+00:00"
    },
    persistent_layer: {
      original_intent: "intent",
      root_prompt: "root",
      root_context: {},
      master_contract: null,
      decisions: [],
      adrs: [],
      open_questions: [],
      node_summaries: []
    },
    working_layer: {
      recent_facts: [],
      active_assumptions: [],
      current_scope_fence: { allowed_paths: [], forbidden_paths: [] },
      sibling_contract_snapshots: [],
      pending_plan_reconfirmations: [],
      deferred_replan_nodes: []
    },
    tree_state: {
      node_registry: nodeRegistry,
      current_node_id: nodeRegistry[0]?.id ?? null,
      current_gate_id: null
    },
    gate_runs: [],
    snapshot_version: 1,
    last_audit_seq: 1,
    updated_at: "2026-03-05T00:00:00+00:00",
    schema_version: "1"
  };
}

describe("WorkflowGraph actions", () => {
  it("uses the clicked node id and selected split mode for split actions", async () => {
    const onSplitNode = vi.fn(async () => undefined);
    const nodes = [
      buildNode("NODE_ROOT", "draft", "Root", {
        type: "epic",
        parent_id: null,
        children_ids: ["NODE_A", "NODE_B"],
        depth: 0
      }),
      buildNode("NODE_A", "planned", "Alpha"),
      buildNode("NODE_B", "planned", "Beta")
    ];

    render(
      <WorkflowGraph
        nodes={nodes}
        currentNodeId="NODE_A"
        selectedNodeId="NODE_A"
        onNodeClick={vi.fn()}
        collapseOverrides={{}}
        onToggleCollapse={vi.fn()}
        onVisibleSelectionFallback={vi.fn()}
        snapshot={buildSnapshot(nodes)}
        splitWarnings={[]}
        splitLoadingMode={null}
        isSavingPrompt={false}
        planningNodeId={null}
        isPreviewMode={false}
        onSplitNode={onSplitNode}
        onPlanGates={vi.fn(async () => undefined)}
        onFinishTask={vi.fn(async () => undefined)}
        onSavePrompt={vi.fn(async () => undefined)}
        onRetrySplit={vi.fn(async () => undefined)}
        onOpenBreadcrumb={vi.fn()}
        onToggleFullscreen={vi.fn()}
      />
    );

    const nodeB = screen.getByTestId("rf-node-NODE_B");
    fireEvent.click(within(nodeB).getByRole("button", { name: "Node actions" }));
    fireEvent.click(within(nodeB).getByText("Slice"));

    expect(onSplitNode).toHaveBeenCalledWith("NODE_B", "slice");
  });

  it("uses the clicked node id for finish actions", async () => {
    const onFinishTask = vi.fn(async () => undefined);
    const nodes = [
      buildNode("NODE_ROOT", "draft", "Root", {
        type: "epic",
        parent_id: null,
        children_ids: ["NODE_A", "NODE_B"],
        depth: 0
      }),
      buildNode("NODE_A", "planned", "Alpha"),
      buildNode("NODE_B", "planned", "Beta")
    ];

    render(
      <WorkflowGraph
        nodes={nodes}
        currentNodeId="NODE_A"
        selectedNodeId="NODE_A"
        onNodeClick={vi.fn()}
        collapseOverrides={{}}
        onToggleCollapse={vi.fn()}
        onVisibleSelectionFallback={vi.fn()}
        snapshot={buildSnapshot(nodes)}
        splitWarnings={[]}
        splitLoadingMode={null}
        isSavingPrompt={false}
        planningNodeId={null}
        isPreviewMode={false}
        onSplitNode={vi.fn(async () => undefined)}
        onPlanGates={vi.fn(async () => undefined)}
        onFinishTask={onFinishTask}
        onSavePrompt={vi.fn(async () => undefined)}
        onRetrySplit={vi.fn(async () => undefined)}
        onOpenBreadcrumb={vi.fn()}
        onToggleFullscreen={vi.fn()}
      />
    );

    const nodeB = screen.getByTestId("rf-node-NODE_B");
    fireEvent.click(within(nodeB).getByRole("button", { name: "Node actions" }));
    fireEvent.click(within(nodeB).getByText("Finish Task"));

    expect(onFinishTask).toHaveBeenCalledWith("NODE_B");
  });

  it("keeps finish visible for needs_replan leaf nodes even when split is hidden", () => {
    const nodes = [
      buildNode("NODE_ROOT", "draft", "Root", {
        type: "epic",
        parent_id: null,
        children_ids: ["NODE_NEEDS"],
        depth: 0
      }),
      buildNode("NODE_NEEDS", "needs_replan", "Needs replan")
    ];

    render(
      <WorkflowGraph
        nodes={nodes}
        currentNodeId="NODE_NEEDS"
        selectedNodeId="NODE_NEEDS"
        onNodeClick={vi.fn()}
        collapseOverrides={{}}
        onToggleCollapse={vi.fn()}
        onVisibleSelectionFallback={vi.fn()}
        snapshot={buildSnapshot(nodes)}
        splitWarnings={[]}
        splitLoadingMode={null}
        isSavingPrompt={false}
        planningNodeId={null}
        isPreviewMode={false}
        onSplitNode={vi.fn(async () => undefined)}
        onPlanGates={vi.fn(async () => undefined)}
        onFinishTask={vi.fn(async () => undefined)}
        onSavePrompt={vi.fn(async () => undefined)}
        onRetrySplit={vi.fn(async () => undefined)}
        onOpenBreadcrumb={vi.fn()}
        onToggleFullscreen={vi.fn()}
      />
    );

    const node = screen.getByTestId("rf-node-NODE_NEEDS");
    fireEvent.click(within(node).getByRole("button", { name: "Node actions" }));

    expect(within(node).getByText("Finish Task")).toBeInTheDocument();
    expect(within(node).queryByText("Walking Skeleton")).not.toBeInTheDocument();
  });
});

describe("NodeInfoPanel finish prompt override", () => {
  it("sends prompt_override only when the draft differs from the stored prompt", () => {
    const onFinishTask = vi.fn(async () => undefined);
    const node = buildNode("NODE_EDIT", "planned", "Current prompt");
    const snapshot = buildSnapshot([node]);

    render(
      <NodeInfoPanel
        node={node}
        currentNodeId="NODE_EDIT"
        snapshot={snapshot}
        splitWarnings={[]}
        splitLoadingMode={null}
        isSavingPrompt={false}
        planningNodeId={null}
        isPreviewMode={false}
        onClose={vi.fn()}
        onSplitNode={vi.fn(async () => undefined)}
        onPlanGates={vi.fn(async () => undefined)}
        onFinishTask={onFinishTask}
        onSavePrompt={vi.fn(async () => undefined)}
        onRetrySplit={vi.fn(async () => undefined)}
      />
    );

    fireEvent.click(screen.getByRole("button", { name: "Finish Task" }));
    expect(onFinishTask).toHaveBeenCalledWith("NODE_EDIT", undefined);

    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Edited prompt" } });
    fireEvent.click(screen.getByRole("button", { name: "Finish Task" }));
    expect(onFinishTask).toHaveBeenLastCalledWith("NODE_EDIT", "Edited prompt");
  });
});
