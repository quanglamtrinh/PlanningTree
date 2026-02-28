import React, { useEffect, useMemo, useRef } from "react";
import ReactFlow, {
  Background,
  Controls,
  Handle,
  MarkerType,
  Position,
  useNodesInitialized,
  useReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "reactflow";
import "reactflow/dist/style.css";

import type { NodeRecord } from "../../contracts";

type Props = {
  nodes: NodeRecord[];
  currentNodeId: string | null;
  selectedNodeId: string | null;
  onNodeClick: (nodeId: string) => void;
  collapseOverrides: Record<string, boolean>;
  onToggleCollapse: (nodeId: string) => void;
  onVisibleSelectionFallback: (nodeId: string | null) => void;
  showSuperseded?: boolean;
};

function statusColor(status: string): string {
  switch (status) {
    case "closed":
      return "#4aa06a";
    case "locked":
      return "#8a8a8a";
    case "running":
      return "#d89a35";
    case "draft":
      return "#4f6dd6";
    case "planned":
      return "#4f6dd6";
    case "blocked":
      return "#c44a4a";
    case "needs_replan":
      return "#6e56b3";
    default:
      return "#7a8796";
  }
}

export function defaultCollapsedForStatus(status: string): boolean {
  return status === "locked" || status === "closed";
}

export function computeEffectiveCollapsed(status: string, override?: boolean): boolean {
  if (typeof override === "boolean") {
    return override;
  }
  return defaultCollapsedForStatus(status);
}

type GraphNodeData = {
  label: string;
  displayName: string;
  fullPath: string;
  nodeId: string;
  status: string;
  isCurrent: boolean;
  isSelected: boolean;
  isSuperseded: boolean;
  hasChildren: boolean;
  isCollapsed: boolean;
  directHiddenChildrenCount: number;
  onToggleCollapse: (nodeId: string) => void;
};

type SafeNode = {
  id: string;
  type: string;
  status: string;
  depth: number;
  prompt: string;
  transitionType: "DEEPEN" | "NEW_SCOPE";
  parentId: string | null;
  childrenIds: string[];
  isSuperseded: boolean;
  hierarchicalNumber: string;
  shortTitle: string;
};

function buildChildrenMap(nodes: SafeNode[]): Map<string, string[]> {
  const nodeIds = new Set(nodes.map((node) => node.id));
  const byParentFromParentId = new Map<string, string[]>();

  for (const node of nodes) {
    const parentId = node.parentId;
    if (!parentId || !nodeIds.has(parentId)) {
      continue;
    }
    const existing = byParentFromParentId.get(parentId) ?? [];
    existing.push(node.id);
    byParentFromParentId.set(parentId, existing);
  }

  const merged = new Map<string, string[]>();
  for (const node of nodes) {
    const set = new Set<string>();
    for (const childId of node.childrenIds) {
      if (nodeIds.has(childId)) {
        set.add(childId);
      }
    }
    for (const childId of byParentFromParentId.get(node.id) ?? []) {
      set.add(childId);
    }
    merged.set(node.id, Array.from(set));
  }

  return merged;
}

function normalizeNode(node: NodeRecord): SafeNode | null {
  if (typeof node.id !== "string" || node.id.length === 0) {
    return null;
  }
  const depth = Number.isFinite(node.depth) ? node.depth : 0;
  const prompt =
    typeof node.prompt === "string"
      ? node.prompt
      : typeof node.goal_parse?.what === "string"
      ? node.goal_parse.what
      : "";
  const childrenIds = Array.isArray(node.children_ids)
    ? node.children_ids.filter((childId): childId is string => typeof childId === "string" && childId.length > 0)
    : [];
  return {
    id: node.id,
    type: typeof node.type === "string" ? node.type : "task",
    status: typeof node.status === "string" ? node.status : "draft",
    depth,
    prompt,
    transitionType: node.transition_type === "NEW_SCOPE" ? "NEW_SCOPE" : "DEEPEN",
    parentId: typeof node.parent_id === "string" ? node.parent_id : null,
    childrenIds,
    isSuperseded: Boolean(node.is_superseded),
    hierarchicalNumber: typeof node.hierarchical_number === "string" ? node.hierarchical_number.trim() : "",
    shortTitle: typeof node.short_title === "string" ? node.short_title.trim() : "",
  };
}

function displayNameFromNode(node: SafeNode): string {
  const title = node.shortTitle || "Untitled Node";
  if (node.hierarchicalNumber) {
    return `${node.hierarchicalNumber} · ${title}`;
  }
  return title;
}

function typeLabelForNode(node: SafeNode): string {
  if (node.id === "NODE_ROOT" || !node.parentId) {
    return "Root";
  }
  if (node.type === "epic") {
    return "Epic";
  }
  if (node.type === "phase") {
    return "Phase";
  }
  if (node.type === "task" && node.transitionType === "NEW_SCOPE") {
    return "Slice";
  }
  return "Task";
}

function splitDisplayName(displayName: string): { numberPart: string; titlePart: string } {
  const marker = " · ";
  const index = displayName.indexOf(marker);
  if (index < 0) {
    return { numberPart: "", titlePart: displayName };
  }
  return {
    numberPart: displayName.slice(0, index),
    titlePart: displayName.slice(index + marker.length),
  };
}

function findRootNodeIds(nodes: SafeNode[], nodeById: Map<string, SafeNode>): string[] {
  const roots = nodes
    .filter((node) => !node.parentId || !nodeById.has(node.parentId))
    .map((node) => node.id);
  if (roots.length === 0 && nodes.length > 0) {
    roots.push(nodes[0].id);
  }
  return roots;
}

function computeCollapsedById(nodes: SafeNode[], collapseOverrides: Record<string, boolean>): Map<string, boolean> {
  const map = new Map<string, boolean>();
  for (const node of nodes) {
    const override = Object.prototype.hasOwnProperty.call(collapseOverrides, node.id)
      ? collapseOverrides[node.id]
      : undefined;
    map.set(node.id, computeEffectiveCollapsed(node.status, override));
  }
  return map;
}

export function computeHiddenNodeIdsForCollapse(
  roots: string[],
  childrenById: Map<string, string[]>,
  collapsedById: Map<string, boolean>
): Set<string> {
  const hidden = new Set<string>();
  const visited = new Set<string>();

  const visit = (nodeId: string, ancestorCollapsed: boolean) => {
    if (visited.has(nodeId)) {
      return;
    }
    visited.add(nodeId);
    if (ancestorCollapsed) {
      hidden.add(nodeId);
    }
    const nextAncestorCollapsed = ancestorCollapsed || Boolean(collapsedById.get(nodeId));
    for (const childId of childrenById.get(nodeId) ?? []) {
      visit(childId, nextAncestorCollapsed);
    }
  };

  for (const rootId of roots) {
    visit(rootId, false);
  }

  // Keep orphan nodes deterministic.
  for (const nodeId of collapsedById.keys()) {
    if (!visited.has(nodeId)) {
      visit(nodeId, false);
    }
  }

  return hidden;
}

export function findVisibleSelectionFallback(
  selectedNodeId: string | null,
  visibleNodeIds: Set<string>,
  parentById: Map<string, string | null>
): string | null {
  if (!selectedNodeId || visibleNodeIds.has(selectedNodeId)) {
    return selectedNodeId;
  }

  let currentId: string | null = selectedNodeId;
  const visited = new Set<string>();
  while (currentId && !visited.has(currentId)) {
    visited.add(currentId);
    const parentId = parentById.get(currentId);
    if (!parentId) {
      return null;
    }
    if (visibleNodeIds.has(parentId)) {
      return parentId;
    }
    currentId = parentId;
  }

  return null;
}

function WorkflowNode(props: NodeProps<GraphNodeData>) {
  const { id, data } = props;
  const parts = splitDisplayName(data.displayName);
  const isLocked = data.status === "locked";
  const isClosed = data.status === "closed";

  return (
    <div style={{ position: "relative" }}>
      <Handle
        type="target"
        position={Position.Left}
        isConnectable={false}
        style={{
          width: 10,
          height: 10,
          border: "2px solid #4258bf",
          background: "#f7f8ff",
        }}
      />
      <div
        data-testid={`graph-node-${id}`}
        title={data.fullPath}
        style={{
          width: 210,
          border: data.isSelected
            ? "2px solid #3f6fcc"
            : data.isCurrent
            ? "2px solid #86a93b"
            : `1px ${isLocked ? "dashed" : "solid"} #d3d5d9`,
          backgroundColor: "#f8f8f6",
          color: "#1b2430",
          borderRadius: 12,
          padding: 10,
          fontSize: 12,
          boxShadow: data.isSelected ? "0 0 0 3px rgba(79,109,214,0.18)" : "0 1px 0 rgba(0,0,0,0.05)",
          opacity: data.isSuperseded ? 0.48 : isLocked ? 0.5 : 1,
        }}
      >
        <div style={{ display: "flex", justifyContent: "space-between", gap: 6, marginBottom: 6 }}>
          <strong style={{ fontSize: 11, lineHeight: 1.2 }}>
            {parts.numberPart ? (
              <>
                <span style={data.isSuperseded ? { textDecoration: "line-through" } : undefined}>{parts.numberPart}</span>
                <span> · {parts.titlePart}</span>
              </>
            ) : (
              parts.titlePart
            )}
          </strong>
          <div style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
            {data.hasChildren ? (
              <button
                type="button"
                data-testid={`collapse-toggle-${id}`}
                className="graph-collapse-toggle"
                aria-label={data.isCollapsed ? "Expand node" : "Collapse node"}
                title={data.isCollapsed ? "Expand" : "Collapse"}
                onClick={(event) => {
                  event.preventDefault();
                  event.stopPropagation();
                  data.onToggleCollapse(data.nodeId);
                }}
              >
                {data.isCollapsed ? "+" : "-"}
              </button>
            ) : null}
            <span
              style={{
                fontSize: 10,
                padding: "2px 8px",
                borderRadius: 999,
                backgroundColor: `${statusColor(data.status)}22`,
                color: statusColor(data.status),
                fontWeight: 600,
              }}
            >
              {data.status}
            </span>
          </div>
        </div>
        <div style={{ fontSize: 10, color: "#566172", marginBottom: 4 }}>{data.nodeId}</div>
        <div style={{ whiteSpace: "pre-wrap", lineHeight: 1.35 }}>{data.label}</div>

        {isClosed ? (
          <span
            style={{
              position: "absolute",
              top: 8,
              right: 8,
              width: 16,
              height: 16,
              borderRadius: "50%",
              background: "#2E7D32",
              color: "#fff",
              fontSize: 11,
              lineHeight: "16px",
              textAlign: "center",
              fontWeight: 700,
            }}
          >
            ✓
          </span>
        ) : null}

        {data.isCollapsed && data.directHiddenChildrenCount > 0 ? (
          <span className="graph-collapsed-count" data-testid={`collapsed-count-${id}`}>
            +{data.directHiddenChildrenCount}
          </span>
        ) : null}
      </div>
      <Handle
        type="source"
        position={Position.Right}
        isConnectable={false}
        style={{
          width: 10,
          height: 10,
          border: "2px solid #4258bf",
          background: "#f7f8ff",
        }}
      />
    </div>
  );
}

const nodeTypes = {
  workflow: WorkflowNode,
};

type AutoFitProps = {
  fitKey: string;
};

function AutoFitOverview({ fitKey }: AutoFitProps) {
  const { fitView } = useReactFlow();
  const nodesInitialized = useNodesInitialized();
  const lastFitKeyRef = useRef<string | null>(null);

  useEffect(() => {
    if (!nodesInitialized) {
      return;
    }
    if (lastFitKeyRef.current === fitKey) {
      return;
    }
    lastFitKeyRef.current = fitKey;
    const timer = window.setTimeout(() => {
      void fitView({
        padding: 0.22,
        includeHiddenNodes: false,
        duration: 300,
      });
    }, 0);
    return () => window.clearTimeout(timer);
  }, [fitView, fitKey, nodesInitialized]);

  return null;
}

export function WorkflowGraph({
  nodes,
  currentNodeId,
  selectedNodeId,
  onNodeClick,
  collapseOverrides,
  onToggleCollapse,
  onVisibleSelectionFallback,
  showSuperseded = false,
}: Props) {
  const safeNodes = useMemo(() => {
    const seen = new Set<string>();
    const normalized: SafeNode[] = [];
    for (const node of nodes) {
      const item = normalizeNode(node);
      if (!item || seen.has(item.id)) {
        continue;
      }
      if (item.isSuperseded && !showSuperseded) {
        continue;
      }
      seen.add(item.id);
      normalized.push(item);
    }
    return normalized;
  }, [nodes, showSuperseded]);

  const childrenById = useMemo(() => buildChildrenMap(safeNodes), [safeNodes]);
  const nodeById = useMemo(() => new Map(safeNodes.map((node) => [node.id, node])), [safeNodes]);

  const roots = useMemo(() => findRootNodeIds(safeNodes, nodeById), [safeNodes, nodeById]);

  const collapsedById = useMemo(
    () => computeCollapsedById(safeNodes, collapseOverrides),
    [safeNodes, collapseOverrides]
  );

  const hiddenByCollapse = useMemo(
    () => computeHiddenNodeIdsForCollapse(roots, childrenById, collapsedById),
    [roots, childrenById, collapsedById]
  );

  const visibleNodes = useMemo(
    () => safeNodes.filter((node) => !hiddenByCollapse.has(node.id)),
    [safeNodes, hiddenByCollapse]
  );

  const visibleNodeIds = useMemo(() => new Set(visibleNodes.map((node) => node.id)), [visibleNodes]);

  const parentById = useMemo(() => {
    const map = new Map<string, string | null>();
    for (const node of safeNodes) {
      map.set(node.id, node.parentId);
    }
    return map;
  }, [safeNodes]);

  const selectionFallbackId = useMemo(
    () => findVisibleSelectionFallback(selectedNodeId, visibleNodeIds, parentById),
    [selectedNodeId, visibleNodeIds, parentById]
  );

  useEffect(() => {
    if (selectedNodeId && !visibleNodeIds.has(selectedNodeId)) {
      onVisibleSelectionFallback(selectionFallbackId);
    }
  }, [selectedNodeId, visibleNodeIds, selectionFallbackId, onVisibleSelectionFallback]);

  const visibleChildrenById = useMemo(() => buildChildrenMap(visibleNodes), [visibleNodes]);
  const visibleNodeById = useMemo(() => new Map(visibleNodes.map((node) => [node.id, node])), [visibleNodes]);

  const fullPathById = useMemo(() => {
    const map = new Map<string, string>();
    for (const node of safeNodes) {
      const visited = new Set<string>();
      const segments: string[] = [];
      let current: SafeNode | undefined = node;
      while (current && !visited.has(current.id)) {
        visited.add(current.id);
        if (current.id === "NODE_ROOT" || !current.parentId) {
          segments.push("Root");
        } else {
          segments.push(`${typeLabelForNode(current)} ${displayNameFromNode(current)}`);
        }
        current = current.parentId ? nodeById.get(current.parentId) : undefined;
      }
      map.set(node.id, segments.reverse().join(" > "));
    }
    return map;
  }, [safeNodes, nodeById]);

  const layout = useMemo(() => {
    const hasParent = new Set<string>();

    for (const node of visibleNodes) {
      const children = visibleChildrenById.get(node.id) ?? [];
      for (const childId of children) {
        hasParent.add(childId);
      }
    }

    const visibleRoots = visibleNodes
      .filter((node) => !node.parentId || !visibleNodeById.has(node.parentId))
      .map((node) => node.id);
    if (visibleRoots.length === 0 && visibleNodes.length > 0) {
      visibleRoots.push(visibleNodes[0].id);
    }

    const spanMemo = new Map<string, number>();
    const computeSpan = (nodeId: string, visiting = new Set<string>()): number => {
      if (visiting.has(nodeId)) {
        return 1;
      }
      const cached = spanMemo.get(nodeId);
      if (cached !== undefined) {
        return cached;
      }
      const nextVisiting = new Set(visiting);
      nextVisiting.add(nodeId);
      const children = visibleChildrenById.get(nodeId) ?? [];
      let span = 1;
      if (children.length === 1) {
        span = computeSpan(children[0], nextVisiting);
      } else if (children.length > 1) {
        span = children.reduce((total, childId) => total + computeSpan(childId, nextVisiting), 0);
      }
      spanMemo.set(nodeId, Math.max(1, span));
      return Math.max(1, span);
    };

    const depthById = new Map<string, number>();
    const assignDepth = (nodeId: string, depth: number, visiting = new Set<string>()) => {
      if (visiting.has(nodeId)) {
        return;
      }
      const currentDepth = depthById.get(nodeId);
      if (currentDepth !== undefined && currentDepth <= depth) {
        return;
      }
      depthById.set(nodeId, depth);
      const nextVisiting = new Set(visiting);
      nextVisiting.add(nodeId);
      for (const childId of visibleChildrenById.get(nodeId) ?? []) {
        assignDepth(childId, depth + 1, nextVisiting);
      }
    };

    const yUnitById = new Map<string, number>();
    const assignY = (nodeId: string, centerY: number, visiting = new Set<string>()) => {
      if (visiting.has(nodeId)) {
        return;
      }
      yUnitById.set(nodeId, centerY);
      const children = visibleChildrenById.get(nodeId) ?? [];
      if (children.length === 0) {
        return;
      }
      const nextVisiting = new Set(visiting);
      nextVisiting.add(nodeId);
      if (children.length === 1) {
        assignY(children[0], centerY, nextVisiting);
        return;
      }
      const totalSpan = children.reduce((sum, childId) => sum + computeSpan(childId), 0);
      let cursor = centerY - totalSpan / 2;
      for (const childId of children) {
        const childSpan = computeSpan(childId);
        const childCenter = cursor + childSpan / 2;
        assignY(childId, childCenter, nextVisiting);
        cursor += childSpan;
      }
    };

    for (const rootId of visibleRoots) {
      assignDepth(rootId, 0);
    }

    if (visibleRoots.length === 1) {
      assignY(visibleRoots[0], 0);
    } else if (visibleRoots.length > 1) {
      const totalRootSpan = visibleRoots.reduce((sum, rootId) => sum + computeSpan(rootId), 0);
      let cursor = -totalRootSpan / 2;
      for (const rootId of visibleRoots) {
        const rootSpan = computeSpan(rootId);
        const rootCenter = cursor + rootSpan / 2;
        assignY(rootId, rootCenter);
        cursor += rootSpan;
      }
    }

    // Orphan safety: keep unmatched nodes visible.
    for (const node of visibleNodes) {
      if (!depthById.has(node.id)) {
        depthById.set(node.id, node.depth);
      }
      if (!yUnitById.has(node.id)) {
        yUnitById.set(node.id, 0);
      }
      if (!hasParent.has(node.id) && !visibleRoots.includes(node.id)) {
        visibleRoots.push(node.id);
      }
    }

    return { depthById, yUnitById };
  }, [visibleNodes, visibleChildrenById, visibleNodeById]);

  const flowNodes = useMemo(
    () =>
      visibleNodes.map<Node<GraphNodeData>>((node) => {
        const directChildren = childrenById.get(node.id) ?? [];
        const isCollapsed = Boolean(collapsedById.get(node.id));
        return {
          id: node.id,
          type: "workflow",
          position: {
            x: (layout.depthById.get(node.id) ?? node.depth) * 290,
            y: (layout.yUnitById.get(node.id) ?? 0) * 140,
          },
          style: {
            width: 220,
            height: 104,
            border: "none",
            background: "transparent",
            padding: 0,
          },
          sourcePosition: Position.Right,
          targetPosition: Position.Left,
          data: {
            label: node.prompt || node.type,
            displayName: displayNameFromNode(node),
            fullPath: fullPathById.get(node.id) ?? displayNameFromNode(node),
            nodeId: node.id,
            status: node.status,
            isCurrent: node.id === currentNodeId,
            isSelected: node.id === selectedNodeId,
            isSuperseded: node.isSuperseded,
            hasChildren: directChildren.length > 0,
            isCollapsed,
            directHiddenChildrenCount: isCollapsed ? directChildren.length : 0,
            onToggleCollapse,
          },
        };
      }),
    [
      visibleNodes,
      childrenById,
      collapsedById,
      currentNodeId,
      selectedNodeId,
      layout,
      fullPathById,
      onToggleCollapse,
    ]
  );

  const flowEdges = useMemo(() => {
    const nodeIds = new Set(visibleNodes.map((node) => node.id));
    const edges: Edge[] = [];
    for (const node of visibleNodes) {
      for (const childId of visibleChildrenById.get(node.id) ?? []) {
        if (!nodeIds.has(childId)) {
          continue;
        }
        edges.push({
          id: `e-${node.id}-${childId}`,
          source: node.id,
          target: childId,
          type: "smoothstep",
          style: { stroke: "#4258bf", strokeWidth: 2.5 },
          markerEnd: {
            type: MarkerType.ArrowClosed,
            color: "#4258bf",
            width: 22,
            height: 22,
          },
        });
      }
    }
    return edges;
  }, [visibleNodes, visibleChildrenById]);

  // Keep auto-fit tied to snapshot/tree structure changes, not manual collapse toggles.
  const fitKey = useMemo(() => {
    const nodePart = safeNodes
      .map((node) => `${node.id}:${node.parentId ?? "root"}:${node.status}:${node.depth}`)
      .join("|");
    const edgePart = safeNodes
      .map((node) => `${node.id}->${(childrenById.get(node.id) ?? []).join(",")}`)
      .join("|");
    return `${nodePart}__${edgePart}__${showSuperseded ? "with_superseded" : "without_superseded"}`;
  }, [safeNodes, childrenById, showSuperseded]);

  return (
    <div className="graph-shell">
      <ReactFlow
        nodes={flowNodes}
        edges={flowEdges}
        fitView
        minZoom={0.05}
        maxZoom={2}
        nodeTypes={nodeTypes}
        defaultEdgeOptions={{
          type: "smoothstep",
          style: { stroke: "#4258bf", strokeWidth: 2.5 },
          markerEnd: {
            type: MarkerType.ArrowClosed,
            color: "#4258bf",
            width: 22,
            height: 22,
          },
        }}
        onNodeClick={(_, node) => onNodeClick(node.id)}
      >
        <AutoFitOverview fitKey={fitKey} />
        <Background color="#e8dcc0" gap={28} />
        <Controls />
      </ReactFlow>
    </div>
  );
}
