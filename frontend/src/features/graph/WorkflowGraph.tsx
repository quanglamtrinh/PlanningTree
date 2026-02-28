import React, { useEffect, useMemo } from "react";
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
  type NodeProps
} from "reactflow";
import "reactflow/dist/style.css";

import type { NodeRecord } from "../../contracts";

type Props = {
  nodes: NodeRecord[];
  currentNodeId: string | null;
  selectedNodeId: string | null;
  onNodeClick: (nodeId: string) => void;
};

function statusColor(status: string): string {
  switch (status) {
    case "closed":
      return "#4aa06a";
    case "running":
      return "#d89a35";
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

type GraphNodeData = {
  label: string;
  displayName: string;
  fullPath: string;
  nodeId: string;
  status: string;
  isCurrent: boolean;
  isSelected: boolean;
  isSuperseded: boolean;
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
    hierarchicalNumber:
      typeof node.hierarchical_number === "string" ? node.hierarchical_number.trim() : "",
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

function WorkflowNode(props: NodeProps<GraphNodeData>) {
  const { id, data } = props;
  const parts = splitDisplayName(data.displayName);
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
          background: "#f7f8ff"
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
              : "1px solid #d3d5d9",
          backgroundColor: "#f8f8f6",
          color: "#1b2430",
          borderRadius: 12,
          padding: 10,
          fontSize: 12,
          boxShadow: data.isSelected ? "0 0 0 3px rgba(79,109,214,0.18)" : "0 1px 0 rgba(0,0,0,0.05)",
          opacity: data.isSuperseded ? 0.48 : 1,
        }}
      >
        <div style={{ display: "flex", justifyContent: "space-between", gap: 6, marginBottom: 6 }}>
          <strong style={{ fontSize: 11, lineHeight: 1.2 }}>
            {parts.numberPart ? (
              <>
                <span style={data.isSuperseded ? { textDecoration: "line-through" } : undefined}>
                  {parts.numberPart}
                </span>
                <span> · {parts.titlePart}</span>
              </>
            ) : (
              parts.titlePart
            )}
          </strong>
          <span
            style={{
              fontSize: 10,
              padding: "2px 8px",
              borderRadius: 999,
              backgroundColor: `${statusColor(data.status)}22`,
              color: statusColor(data.status),
              fontWeight: 600
            }}
          >
            {data.status}
          </span>
        </div>
        <div style={{ fontSize: 10, color: "#566172", marginBottom: 4 }}>{data.nodeId}</div>
        <div style={{ whiteSpace: "pre-wrap", lineHeight: 1.35 }}>{data.label}</div>
      </div>
      <Handle
        type="source"
        position={Position.Right}
        isConnectable={false}
        style={{
          width: 10,
          height: 10,
          border: "2px solid #4258bf",
          background: "#f7f8ff"
        }}
      />
    </div>
  );
}

const nodeTypes = {
  workflow: WorkflowNode
};

type AutoFitProps = {
  fitKey: string;
};

function AutoFitOverview({ fitKey }: AutoFitProps) {
  const { fitView } = useReactFlow();
  const nodesInitialized = useNodesInitialized();

  useEffect(() => {
    if (!nodesInitialized) {
      return;
    }
    const timer = window.setTimeout(() => {
      void fitView({
        padding: 0.22,
        includeHiddenNodes: true,
        duration: 300
      });
    }, 0);
    return () => window.clearTimeout(timer);
  }, [fitView, fitKey, nodesInitialized]);

  return null;
}

export function WorkflowGraph({ nodes, currentNodeId, selectedNodeId, onNodeClick }: Props) {
  const safeNodes = useMemo(() => {
    const seen = new Set<string>();
    const normalized: SafeNode[] = [];
    for (const node of nodes) {
      const item = normalizeNode(node);
      if (!item || seen.has(item.id)) {
        continue;
      }
      seen.add(item.id);
      normalized.push(item);
    }
    return normalized;
  }, [nodes]);

  const childrenById = useMemo(() => buildChildrenMap(safeNodes), [safeNodes]);
  const nodeById = useMemo(() => new Map(safeNodes.map((node) => [node.id, node])), [safeNodes]);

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

    for (const node of safeNodes) {
      const children = childrenById.get(node.id) ?? [];
      for (const childId of children) {
        hasParent.add(childId);
      }
    }

    const roots = safeNodes
      .filter((node) => !node.parentId || !nodeById.has(node.parentId))
      .map((node) => node.id);
    if (roots.length === 0 && safeNodes.length > 0) {
      roots.push(safeNodes[0].id);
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
      const children = childrenById.get(nodeId) ?? [];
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
      for (const childId of childrenById.get(nodeId) ?? []) {
        assignDepth(childId, depth + 1, nextVisiting);
      }
    };

    const yUnitById = new Map<string, number>();
    const assignY = (nodeId: string, centerY: number, visiting = new Set<string>()) => {
      if (visiting.has(nodeId)) {
        return;
      }
      yUnitById.set(nodeId, centerY);
      const children = childrenById.get(nodeId) ?? [];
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

    for (const rootId of roots) {
      assignDepth(rootId, 0);
    }

    if (roots.length === 1) {
      assignY(roots[0], 0);
    } else if (roots.length > 1) {
      const totalRootSpan = roots.reduce((sum, rootId) => sum + computeSpan(rootId), 0);
      let cursor = -totalRootSpan / 2;
      for (const rootId of roots) {
        const rootSpan = computeSpan(rootId);
        const rootCenter = cursor + rootSpan / 2;
        assignY(rootId, rootCenter);
        cursor += rootSpan;
      }
    }

    // Orphan safety: keep unmatched nodes visible.
    for (const node of safeNodes) {
      if (!depthById.has(node.id)) {
        depthById.set(node.id, node.depth);
      }
      if (!yUnitById.has(node.id)) {
        yUnitById.set(node.id, 0);
      }
      if (!hasParent.has(node.id) && !roots.includes(node.id)) {
        roots.push(node.id);
      }
    }

    return { depthById, yUnitById };
  }, [safeNodes, childrenById]);

  const flowNodes = useMemo(
    () =>
      safeNodes.map<Node<GraphNodeData>>((node) => ({
        id: node.id,
        type: "workflow",
        position: {
          x: (layout.depthById.get(node.id) ?? node.depth) * 290,
          y: (layout.yUnitById.get(node.id) ?? 0) * 140
        },
        style: {
          width: 220,
          height: 104,
          border: "none",
          background: "transparent",
          padding: 0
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
        }
      })),
    [safeNodes, currentNodeId, selectedNodeId, layout, fullPathById]
  );

  const flowEdges = useMemo(() => {
    const nodeIds = new Set(safeNodes.map((node) => node.id));
    const edges: Edge[] = [];
    for (const node of safeNodes) {
      for (const childId of childrenById.get(node.id) ?? []) {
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
            height: 22
          }
        });
      }
    }
    return edges;
  }, [safeNodes, childrenById]);

  const fitKey = useMemo(() => {
    const nodePart = flowNodes
      .map((node) => `${node.id}:${node.position.x}:${node.position.y}`)
      .join("|");
    const edgePart = flowEdges.map((edge) => edge.id).join("|");
    return `${nodePart}__${edgePart}`;
  }, [flowNodes, flowEdges]);

  return (
    <div className="graph-shell">
      <ReactFlow
        nodes={flowNodes}
        edges={flowEdges}
        fitView
        nodeTypes={nodeTypes}
        defaultEdgeOptions={{
          type: "smoothstep",
          style: { stroke: "#4258bf", strokeWidth: 2.5 },
          markerEnd: {
            type: MarkerType.ArrowClosed,
            color: "#4258bf",
            width: 22,
            height: 22
          }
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
