import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import ReactDOM from "react-dom";

import ReactFlow, {
  Background,
  Controls,
  Handle,
  MarkerType,
  Panel,
  Position,
  useNodesInitialized,
  useReactFlow,
  type Edge,
  type Node as FlowNode,
  type NodeProps,
} from "reactflow";
import "reactflow/dist/style.css";

import type { NodeRecord, Snapshot, SplitWarning } from "../../contracts";

/** Read a CSS custom property from :root and re-read whenever the theme changes. */
function useCssVar(property: string, fallback: string): string {
  const [value, setValue] = useState(() => {
    const v = getComputedStyle(document.documentElement).getPropertyValue(property).trim();
    return v || fallback;
  });
  useEffect(() => {
    const observer = new MutationObserver(() => {
      const v = getComputedStyle(document.documentElement).getPropertyValue(property).trim();
      setValue(v || fallback);
    });
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => observer.disconnect();
  }, [property, fallback]);
  return value;
}

type Props = {
  nodes: NodeRecord[];
  currentNodeId: string | null;
  selectedNodeId: string | null;
  onNodeClick: (nodeId: string) => void;
  collapseOverrides: Record<string, boolean>;
  onToggleCollapse: (nodeId: string) => void;
  onVisibleSelectionFallback: (nodeId: string | null) => void;
  showSuperseded?: boolean;
  isFullscreen?: boolean;
  /* ── In-graph detail panel props ── */
  snapshot: Snapshot | null;
  splitWarnings: SplitWarning[];
  splitLoadingMode: "walking_skeleton" | "slice" | null;
  isSavingPrompt: boolean;
  planningNodeId: string | null;
  isPreviewMode: boolean;
  onSplitNode: (
    nodeId: string,
    mode: "walking_skeleton" | "slice",
    promptOverride?: string
  ) => Promise<void>;
  onPlanGates: (nodeId: string) => Promise<void>;
  onFinishTask: (nodeId: string, promptOverride?: string) => Promise<void>;
  onSavePrompt: (nodeId: string, prompt: string) => Promise<void>;
  onRetrySplit: () => Promise<void>;
  onOpenBreadcrumb: (nodeId: string) => void;
  onToggleFullscreen: () => void;
};

function statusColor(status: string): string {
  switch (status) {
    case "closed": return "#3a9460";
    case "locked": return "#8a7a6a";
    case "running": return "#c87d18";
    case "draft": return "#4f6dd6";
    case "planned": return "#4f6dd6";
    case "blocked": return "#c44a4a";
    case "needs_replan": return "#8a56c8";
    default: return "#7a8796";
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
  onInfoClick: (nodeId: string) => void;
  accentColor: string;
  /* ── Action menu ── */
  canSplit: boolean;
  canFinish: boolean;
  isPlanning: boolean;
  splitLoadingMode: "walking_skeleton" | "slice" | null;
  onSplitNode: (mode: "walking_skeleton" | "slice") => void;
  onFinishTask: () => void;
  onMenuOpen: (nodeId: string | null) => void;
  onOpenBreadcrumb: (nodeId: string) => void;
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

const NODE_CARD_WIDTH = 240;
const NODE_WRAPPER_WIDTH = NODE_CARD_WIDTH + 12;
const HORIZONTAL_STEP_PX = 350;
const VERTICAL_UNIT_PX = 22;
const VERTICAL_GAP_PX = 0;
const SIBLING_GAP_UNITS = 0;
const MIN_NODE_SPAN_UNITS = 5;

function estimateTextLines(value: string, charsPerLine: number): number {
  const text = value.trim();
  if (!text) {
    return 1;
  }
  const paragraphs = text.split(/\r?\n/);
  let lines = 0;
  for (const paragraph of paragraphs) {
    const normalized = paragraph.trim();
    if (!normalized) {
      lines += 1;
      continue;
    }
    lines += Math.max(1, Math.ceil(normalized.length / Math.max(8, charsPerLine)));
  }
  return Math.max(1, lines);
}

function estimateNodeHeightPx(node: SafeNode): number {
  const displayName = displayNameFromNode(node);
  const titleLines = estimateTextLines(displayName, 30);
  const labelLines = estimateTextLines(node.prompt || node.type, 34);
  const headerHeight = 42;
  const idLineHeight = 14;
  const contentLineHeight = 16;
  const chromePadding = 30;
  return headerHeight + idLineHeight + titleLines * 13 + labelLines * contentLineHeight + chromePadding;
}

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

/* ── NodeActionMenu: ⚡ badge + inline dropdown (scales with ReactFlow zoom) ── */
type NodeActionMenuProps = {
  nodeId: string;
  canSplit: boolean;
  canFinish: boolean;
  isPlanning: boolean;
  splitLoadingMode: "walking_skeleton" | "slice" | null;
  accentColor: string;
  onSplitNode: (mode: "walking_skeleton" | "slice") => void;
  onFinishTask: () => void;
  onMenuOpen: (nodeId: string | null) => void;
  onOpenBreadcrumb: (nodeId: string) => void;
};

export function NodeActionMenu({
  nodeId,
  canSplit,
  canFinish,
  isPlanning,
  splitLoadingMode,
  accentColor,
  onSplitNode,
  onFinishTask,
  onMenuOpen,
  onOpenBreadcrumb,
}: NodeActionMenuProps) {
  const [open, setOpen] = useState(false);
  const wrapperRef = useRef<HTMLDivElement>(null);

  /* Close on click outside — use capture phase so ReactFlow doesn't swallow the event */
  useEffect(() => {
    if (!open) return;
    const handler = (e: MouseEvent) => {
      if (!wrapperRef.current?.contains(e.target as globalThis.Node)) setOpen(false);
    };
    document.addEventListener("mousedown", handler, true);
    return () => document.removeEventListener("mousedown", handler, true);
  }, [open]);

  /* Elevate / lower ReactFlow node z-index when menu toggles */
  useEffect(() => {
    onMenuOpen(open ? nodeId : null);
  }, [open, nodeId, onMenuOpen]);

  if (!canSplit && !canFinish) return null;

  const busy = splitLoadingMode !== null || isPlanning;

  return (
    /* Container: positioned at bottom-right of card. Lives INSIDE ReactFlow → scales with zoom. */
    <div
      ref={wrapperRef}
      style={{ position: "absolute", bottom: -14, right: -14, zIndex: 20 }}
    >
      {/* ⚡ Badge */}
      <button
        type="button"
        className={`node-action-badge${open ? " is-open" : ""}`}
        title="This node needs action — click to split or finish"
        aria-label="Node actions"
        style={{ background: accentColor, boxShadow: `0 0 0 3px ${accentColor}28` }}
        onClick={(e) => { e.preventDefault(); e.stopPropagation(); setOpen((v) => !v); }}
      >
        <svg width="17" height="17" viewBox="0 0 20 20" fill="currentColor" style={{ display: "block" }}>
          <path d="M11 2L3 11.5h6l-1 6.5 9-10.5H11L11 2Z" />
        </svg>
      </button>

      {/* Inline dropdown — opens upward above the badge so it doesn't overlap the node */}
      {open && (
        <div
          className="node-action-dropdown"
          style={{ position: "absolute", bottom: 0, left: "calc(100% + 8px)" }}
          onClick={(e) => e.stopPropagation()}
        >
          {canSplit ? (
            <>
              <div className="node-action-dropdown__header">Split this node</div>
              <button
                className="node-action-item"
                disabled={busy}
                onClick={() => {
                  setOpen(false);
                  onSplitNode("walking_skeleton");
                }}
              >
                <span className="node-action-item__icon">⿻</span>
                <div className="node-action-item__body">
                  <span className="node-action-item__label">
                    {splitLoadingMode === "walking_skeleton" ? "Splitting..." : "Walking Skeleton"}
                  </span>
                  <span className="node-action-item__desc">Build end-to-end thin slice</span>
                </div>
              </button>
              <button
                className="node-action-item"
                disabled={busy}
                onClick={() => {
                  setOpen(false);
                  onSplitNode("slice");
                }}
              >
                <span className="node-action-item__icon">◧</span>
                <div className="node-action-item__body">
                  <span className="node-action-item__label">
                    {splitLoadingMode === "slice" ? "Splitting..." : "Slice"}
                  </span>
                  <span className="node-action-item__desc">Split into vertical slice</span>
                </div>
              </button>
            </>
          ) : null}
          {canSplit && canFinish ? <div className="node-action-divider" /> : null}
          {canFinish ? (
            <button
              className="node-action-item node-action-item--finish"
              disabled={busy}
              onClick={() => {
                setOpen(false);
                onFinishTask();
              }}
            >
              <span className="node-action-item__icon">✓</span>
              <div className="node-action-item__body">
                <span className="node-action-item__label">
                  {isPlanning ? "Finishing..." : "Finish Task"}
                </span>
                <span className="node-action-item__desc">Run Codex, close node, move to next</span>
              </div>
            </button>
          ) : null}
          {canSplit || canFinish ? <div className="node-action-divider" /> : null}
          <div className="node-action-dropdown__header">Navigate</div>
          <button
            className="node-action-item node-action-item--breadcrumb"
            onClick={() => { setOpen(false); onOpenBreadcrumb(nodeId); }}
          >
            <span className="node-action-item__icon">🗺</span>
            <div className="node-action-item__body">
              <span className="node-action-item__label">Breadcrumb View</span>
              <span className="node-action-item__desc">Open node in breadcrumb view</span>
            </div>
          </button>
        </div>
      )}
    </div>
  );
}


function WorkflowNode(props: NodeProps<GraphNodeData>) {
  const { id, data } = props;
  const parts = splitDisplayName(data.displayName);
  const isLocked = data.status === "locked";
  const isClosed = data.status === "closed";
  const sColor = statusColor(data.status);

  /* Card border logic — use accentColor from theme */
  const cardBorder = data.isSelected
    ? `2px solid ${data.accentColor}`
    : data.isCurrent
      ? "2px solid #22784a"
      : `1.5px ${isLocked ? "dashed" : "solid"} #c8b5a2`;

  const cardShadow = data.isSelected
    ? `0 0 0 3px ${data.accentColor}38, 0 4px 14px rgba(28,17,8,0.18)`
    : "0 2px 6px rgba(28,17,8,0.10), 0 1px 2px rgba(28,17,8,0.06)";

  return (
    <div style={{ position: "relative", overflow: "visible" }}>
      <Handle
        type="target"
        position={Position.Left}
        isConnectable={false}
        style={{
          width: 9,
          height: 9,
          border: `2px solid ${data.accentColor}`,
          background: "#ffffff",
        }}
      />
      <div
        data-testid={`graph-node-${id}`}
        title={data.fullPath}
        style={{
          width: NODE_CARD_WIDTH,
          border: cardBorder,
          backgroundColor: data.isSelected ? "#fffdf9" : "#ffffff",  /* near-white so text pops */
          color: "#1c1108",
          borderRadius: 10,
          padding: "10px 11px",
          fontSize: 12,
          fontFamily: "Inter, 'Segoe UI', sans-serif",
          boxShadow: cardShadow,
          opacity: data.isSuperseded ? 0.42 : isLocked ? 0.55 : 1,
          transition: "box-shadow 0.14s ease, border-color 0.14s ease",
        }}
      >
        {/* Header row */}
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 6, marginBottom: 5 }}>
          <strong style={{ fontSize: 11.5, lineHeight: 1.3, color: "#1c1108", flex: 1, minWidth: 0, fontWeight: 700 }}>
            {parts.numberPart ? (
              <>
                <span
                  style={{
                    color: data.accentColor,   /* follows theme */
                    fontVariantNumeric: "tabular-nums",
                    ...(data.isSuperseded ? { textDecoration: "line-through" } : {}),
                  }}
                >
                  {parts.numberPart}
                </span>
                <span style={{ color: "#3d2b1a" }}> · {parts.titlePart}</span>
              </>
            ) : (
              <span style={{ color: "#1c1108" }}>{parts.titlePart}</span>
            )}
          </strong>
          <div style={{ display: "inline-flex", alignItems: "center", gap: 3, flexShrink: 0 }}>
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
                {data.isCollapsed ? "+" : "−"}
              </button>
            ) : null}
            {/* ℹ Info button — opens detail panel inside graph */}
            <button
              type="button"
              className="graph-info-btn"
              title="View node details"
              aria-label="Node details"
              onClick={(event) => {
                event.preventDefault();
                event.stopPropagation();
                data.onInfoClick(data.nodeId);
              }}
            >
              ℹ
            </button>
            <span
              style={{
                fontSize: 9,
                padding: "2px 7px",
                borderRadius: 999,
                backgroundColor: `${sColor}18`,
                color: sColor,
                fontWeight: 700,
                border: `1px solid ${sColor}35`,
                letterSpacing: "0.04em",
                textTransform: "uppercase",
              }}
            >
              {data.status}
            </span>
          </div>
        </div>

        {/* Node ID */}
        <div
          style={{
            fontSize: 10,
            color: "#6b4c35",           /* was #8c6e5a — darker */
            marginBottom: 5,
            fontFamily: "'JetBrains Mono', Consolas, monospace",
            overflow: "hidden",
            textOverflow: "ellipsis",
            whiteSpace: "nowrap",
          }}
        >
          {data.nodeId}
        </div>

        {/* Prompt / label */}
        <div
          style={{
            fontSize: 11.5,
            color: "#3d2b1a",           /* was #5a4032 — more contrast */
            lineHeight: 1.45,
            overflowWrap: "anywhere",
            wordBreak: "break-word",
          }}
        >
          {data.label}
        </div>

        {/* Closed checkmark */}
        {isClosed ? (
          <span
            style={{
              position: "absolute",
              top: 7,
              right: 7,
              width: 15,
              height: 15,
              borderRadius: "50%",
              background: "#3a9460",
              color: "#fff",
              fontSize: 10,
              lineHeight: "15px",
              textAlign: "center",
              fontWeight: 700,
            }}
          >
            ✓
          </span>
        ) : null}

        {/* Collapsed children count */}
        {data.isCollapsed && data.directHiddenChildrenCount > 0 ? (
          <span className="graph-collapsed-count" data-testid={`collapsed-count-${id}`}>
            +{data.directHiddenChildrenCount}
          </span>
        ) : null}
      </div>
      {/* ── Action strip (right side, outside card) ── */}
      <NodeActionMenu
        nodeId={id}
        canSplit={data.canSplit}
        canFinish={data.canFinish}
        isPlanning={data.isPlanning}
        splitLoadingMode={data.splitLoadingMode}
        accentColor={data.accentColor}
        onSplitNode={data.onSplitNode}
        onFinishTask={data.onFinishTask}
        onMenuOpen={data.onMenuOpen}
        onOpenBreadcrumb={data.onOpenBreadcrumb}
      />
      <Handle
        type="source"
        position={Position.Right}
        isConnectable={false}
        style={{
          width: 9,
          height: 9,
          border: `2px solid ${data.accentColor}`,
          background: "#ffffff",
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

/** FitToFocused: lives inside ReactFlow so fitView is available.
 *  Watches pendingFocusRef; when non-null, fits view to that node and clears ref. */
type FitToFocusedProps = { pendingFocusRef: React.MutableRefObject<string | null> };
function FitToFocused({ pendingFocusRef }: FitToFocusedProps) {
  const { fitView } = useReactFlow();
  const nodesInitialized = useNodesInitialized();
  useEffect(() => {
    if (!nodesInitialized) return;
    const nodeId = pendingFocusRef.current;
    if (!nodeId) return;
    pendingFocusRef.current = null;
    const t = window.setTimeout(() => {
      void fitView({ nodes: [{ id: nodeId }], padding: 1.8, duration: 480, maxZoom: 0.8 });
    }, 30);
    return () => window.clearTimeout(t);
  }); // intentionally no deps — runs every render to catch ref changes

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
  isFullscreen = false,
  snapshot,
  splitWarnings,
  splitLoadingMode,
  isSavingPrompt,
  planningNodeId,
  isPreviewMode,
  onSplitNode,
  onPlanGates,
  onFinishTask,
  onSavePrompt,
  onRetrySplit,
  onOpenBreadcrumb,
  onToggleFullscreen,
}: Props) {
  const edgeColor = useCssVar("--color-edge", "#b34e12");
  const graphBg = useCssVar("--color-graph-bg", "#d9cfc2");
  const bgDotColor = useCssVar("--color-border-strong", "#a8927e");

  /* ── Info panel state (lives outside ReactFlow so it persists) ── */
  const [focusedNodeId, setFocusedNodeId] = useState<string | null>(null);
  // pendingFocusRef is read by FitToFocused (inside ReactFlow) to call fitView
  const pendingFocusRef = useRef<string | null>(null);
  const handleInfoClick = useCallback((nodeId: string) => {
    setFocusedNodeId((prev) => (prev === nodeId ? null : nodeId));
    pendingFocusRef.current = nodeId;  // signal inner component to fit
    onNodeClick(nodeId);
  }, [onNodeClick]);

  /* ── Action menu z-index elevation ── */
  const [openMenuNodeId, setOpenMenuNodeId] = useState<string | null>(null);
  const handleMenuOpen = useCallback((nodeId: string | null) => {
    setOpenMenuNodeId(nodeId);
  }, []);
  const handleOpenBreadcrumb = useCallback((nodeId: string) => {
    onOpenBreadcrumb(nodeId);
  }, [onOpenBreadcrumb]);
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

    const nodeSpanById = new Map<string, number>();
    const getNodeSpanUnits = (nodeId: string): number => {
      const cached = nodeSpanById.get(nodeId);
      if (cached !== undefined) {
        return cached;
      }
      const node = visibleNodeById.get(nodeId);
      const heightPx = node ? estimateNodeHeightPx(node) : 140;
      const spanUnits = Math.max(MIN_NODE_SPAN_UNITS, Math.ceil((heightPx + VERTICAL_GAP_PX) / VERTICAL_UNIT_PX));
      nodeSpanById.set(nodeId, spanUnits);
      return spanUnits;
    };

    const spanMemo = new Map<string, number>();
    const computeSpan = (nodeId: string, visiting = new Set<string>()): number => {
      if (visiting.has(nodeId)) {
        return getNodeSpanUnits(nodeId);
      }
      const cached = spanMemo.get(nodeId);
      if (cached !== undefined) {
        return cached;
      }
      const nextVisiting = new Set(visiting);
      nextVisiting.add(nodeId);
      const children = visibleChildrenById.get(nodeId) ?? [];
      const ownSpan = getNodeSpanUnits(nodeId);
      let span = ownSpan;
      if (children.length === 1) {
        span = Math.max(ownSpan, computeSpan(children[0], nextVisiting));
      } else if (children.length > 1) {
        const childrenSpan = children.reduce((total, childId) => total + computeSpan(childId, nextVisiting), 0);
        const siblingGapTotal = (children.length - 1) * SIBLING_GAP_UNITS;
        span = Math.max(ownSpan, childrenSpan + siblingGapTotal);
      }
      spanMemo.set(nodeId, Math.max(ownSpan, span));
      return Math.max(ownSpan, span);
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
      const totalSpan =
        children.reduce((sum, childId) => sum + computeSpan(childId), 0) + (children.length - 1) * SIBLING_GAP_UNITS;
      let cursor = centerY - totalSpan / 2;
      for (const childId of children) {
        const childSpan = computeSpan(childId);
        const childCenter = cursor + childSpan / 2;
        assignY(childId, childCenter, nextVisiting);
        cursor += childSpan + SIBLING_GAP_UNITS;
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

  /* handleInfoClick now just toggles panel + sets ref; fitView lives in FitToFocused */

  const flowNodes = useMemo(
    () =>
      visibleNodes.map<FlowNode<GraphNodeData>>((node) => {
        const directChildren = childrenById.get(node.id) ?? [];
        const hasActiveChildren = directChildren.some((childId) => {
          const child = nodeById.get(childId);
          return Boolean(child && !child.isSuperseded);
        });
        const isCollapsed = Boolean(collapsedById.get(node.id));
        return {
          id: node.id,
          type: "workflow",
          position: {
            x: (layout.depthById.get(node.id) ?? node.depth) * HORIZONTAL_STEP_PX,
            y: (layout.yUnitById.get(node.id) ?? 0) * VERTICAL_UNIT_PX,
          },
          style: {
            width: NODE_WRAPPER_WIDTH,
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
            onInfoClick: handleInfoClick,
            accentColor: edgeColor,
            /* ── action menu ── */
            canSplit:
              !node.isSuperseded &&
              !isPreviewMode &&
              (node.status === "draft" || node.status === "planned"),
            canFinish:
              !node.isSuperseded &&
              !isPreviewMode &&
              !hasActiveChildren &&
              (node.status === "draft" ||
                node.status === "planned" ||
                node.status === "needs_replan"),
            isPlanning: planningNodeId === node.id,
            splitLoadingMode,
            onSplitNode: (mode: "walking_skeleton" | "slice") =>
              void onSplitNode(node.id, mode),
            onFinishTask: () => void onFinishTask(node.id),
            onMenuOpen: handleMenuOpen,
            onOpenBreadcrumb: handleOpenBreadcrumb,
          },
          /* Elevate this node when its action menu is open so the
             inline dropdown renders above all other ReactFlow nodes */
          zIndex: openMenuNodeId === node.id ? 1000 : 1,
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
      handleInfoClick,
      edgeColor,
      isPreviewMode,
      nodeById,
      planningNodeId,
      splitLoadingMode,
      onSplitNode,
      onFinishTask,
      handleMenuOpen,
      handleOpenBreadcrumb,
      openMenuNodeId,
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
          style: { stroke: edgeColor, strokeWidth: 2.5 },
          markerEnd: {
            type: MarkerType.ArrowClosed,
            color: edgeColor,
            width: 20,
            height: 20,
          },
        });
      }
    }
    return edges;
  }, [visibleNodes, visibleChildrenById, edgeColor]);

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
    <div
      className={`graph-shell${isFullscreen ? " graph-shell--fullscreen" : ""}`}
      style={{ background: graphBg }}
    >
      <ReactFlow
        nodes={flowNodes}
        edges={flowEdges}
        fitView
        minZoom={0.05}
        maxZoom={2}
        nodeTypes={nodeTypes}
        defaultEdgeOptions={{
          type: "smoothstep",
          style: { stroke: edgeColor, strokeWidth: 2.5 },
          markerEnd: {
            type: MarkerType.ArrowClosed,
            color: edgeColor,
            width: 20,
            height: 20,
          },
        }}
        onNodeClick={(_, node) => onNodeClick(node.id)}
        onPaneClick={() => setOpenMenuNodeId(null)}
      >
        <AutoFitOverview fitKey={fitKey} />
        <FitToFocused pendingFocusRef={pendingFocusRef} />
        <Background color={bgDotColor} gap={24} size={0.9} />
        <Controls />

        {/* ── Fullscreen toggle (top-left corner) ── */}
        <Panel position="top-left">
          <button
            type="button"
            className="graph-fullscreen-btn"
            title={isFullscreen ? "Exit fullscreen (Esc)" : "Expand to fullscreen"}
            aria-label={isFullscreen ? "Exit fullscreen" : "Fullscreen"}
            onClick={onToggleFullscreen}
          >
            {isFullscreen ? (
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
                <polyline points="4 14 10 14 10 20" />
                <polyline points="20 10 14 10 14 4" />
                <line x1="10" y1="14" x2="3" y2="21" />
                <line x1="21" y1="3" x2="14" y2="10" />
              </svg>
            ) : (
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
                <polyline points="15 3 21 3 21 9" />
                <polyline points="9 21 3 21 3 15" />
                <line x1="21" y1="3" x2="14" y2="10" />
                <line x1="3" y1="21" x2="10" y2="14" />
              </svg>
            )}
          </button>
        </Panel>

        {/* ── In-graph detail panel ── */}
        {focusedNodeId ? (() => {
          const focusedNode = nodes.find((n) => n.id === focusedNodeId) ?? null;
          return (
            <Panel position="top-right" className="graph-detail-panel">
              <NodeInfoPanel
                node={focusedNode}
                currentNodeId={currentNodeId}
                snapshot={snapshot}
                splitWarnings={splitWarnings}
                splitLoadingMode={splitLoadingMode}
                isSavingPrompt={isSavingPrompt}
                planningNodeId={planningNodeId}
                isPreviewMode={isPreviewMode}
                onClose={() => setFocusedNodeId(null)}
                onSplitNode={onSplitNode}
                onPlanGates={onPlanGates}
                onFinishTask={onFinishTask}
                onSavePrompt={onSavePrompt}
                onRetrySplit={onRetrySplit}
              />
            </Panel>
          );
        })() : null}
      </ReactFlow>
    </div>
  );
}

/* ══════════════════════════════════════════════════════════
   NodeInfoPanel — rendered inside ReactFlow <Panel>
   ══════════════════════════════════════════════════════════ */
type NodeInfoPanelProps = {
  node: NodeRecord | null;
  currentNodeId: string | null;
  snapshot: Snapshot | null;
  splitWarnings: SplitWarning[];
  splitLoadingMode: "walking_skeleton" | "slice" | null;
  isSavingPrompt: boolean;
  planningNodeId: string | null;
  isPreviewMode: boolean;
  onClose: () => void;
  onSplitNode: (
    nodeId: string,
    mode: "walking_skeleton" | "slice",
    promptOverride?: string
  ) => Promise<void>;
  onPlanGates: (nodeId: string) => Promise<void>;
  onFinishTask: (nodeId: string, promptOverride?: string) => Promise<void>;
  onSavePrompt: (nodeId: string, prompt: string) => Promise<void>;
  onRetrySplit: () => Promise<void>;
};

export function NodeInfoPanel({
  node,
  currentNodeId,
  snapshot,
  splitWarnings,
  splitLoadingMode,
  isSavingPrompt,
  planningNodeId,
  isPreviewMode,
  onClose,
  onSplitNode,
  onPlanGates,
  onFinishTask,
  onSavePrompt,
  onRetrySplit,
}: NodeInfoPanelProps) {
  const [promptDraft, setPromptDraft] = useState(
    node?.prompt ?? (typeof node?.goal_parse?.what === "string" ? node.goal_parse.what : "")
  );

  useEffect(() => {
    const next =
      node?.prompt ??
      (typeof node?.goal_parse?.what === "string" ? node.goal_parse.what : "");
    setPromptDraft(next);
  }, [node?.id, node?.prompt, node?.goal_parse?.what]);

  /* ── Snapshot stats ── */
  const openQuestions = Array.isArray(snapshot?.persistent_layer?.open_questions)
    ? (snapshot!.persistent_layer.open_questions as Array<{ status?: string }>)
    : [];
  const assumptions = Array.isArray(snapshot?.working_layer?.active_assumptions)
    ? snapshot!.working_layer.active_assumptions
    : [];
  const pendingItems = Array.isArray(snapshot?.working_layer?.pending_plan_reconfirmations)
    ? (snapshot!.working_layer.pending_plan_reconfirmations as Array<{ status?: string }>)
    : [];
  const deferredItems = Array.isArray(snapshot?.working_layer?.deferred_replan_nodes)
    ? snapshot!.working_layer.deferred_replan_nodes
    : [];
  const nodeRegistry = Array.isArray(snapshot?.tree_state?.node_registry)
    ? snapshot!.tree_state.node_registry
    : [];
  const nodeRegistryById = new Map(nodeRegistry.map((item) => [item.id, item]));
  const unresolved = openQuestions.filter((q) => (q.status ?? "open") === "open").length;
  const pendingRecon = pendingItems.filter((i) => (i.status ?? "pending") === "pending").length;

  /* ── Node flags ── */
  const gatePlan = Array.isArray(node?.gate_plan) ? node!.gate_plan : [];
  const isSuperseded = Boolean(node?.is_superseded);
  const status = node?.status ?? "";
  const isPlanning = planningNodeId === node?.id;
  const currentNodePrompt =
    node?.prompt ?? (typeof node?.goal_parse?.what === "string" ? node.goal_parse.what : "");
  const canSplit = !isSuperseded && !isPreviewMode && (status === "draft" || status === "planned");
  const hasActiveChildren = (node?.children_ids ?? []).some((childId: string) => {
    const child = nodeRegistryById.get(childId);
    return Boolean(child && !child.is_superseded);
  });
  const canFinish =
    !isSuperseded &&
    !isPreviewMode &&
    !hasActiveChildren &&
    (status === "draft" || status === "planned" || status === "needs_replan");
  const canPlanReplan = !isSuperseded && !isPreviewMode && status === "needs_replan";
  const canRetrySplit = splitWarnings.some((w: SplitWarning) => w.recoverable);
  const planningMode = (node as NodeRecord & { planning_mode?: string })?.planning_mode ?? "unset";
  const finishPromptOverride = promptDraft !== currentNodePrompt ? promptDraft : undefined;

  const statusAliasMap: Record<string, string> = {
    draft: "pending", planned: "planned", running: "running",
    closed: "done", locked: "queued", blocked: "blocked",
    needs_replan: "needs_replan",
  };
  const statusAlias = statusAliasMap[status] ?? status;

  return (
    <div className="graph-info-panel">
      {/* Header */}
      <div className="graph-info-panel__header">
        <span className="graph-info-panel__title">Node Detail</span>
        <button
          type="button"
          className="graph-info-panel__close"
          title="Close panel"
          onClick={onClose}
        >
          ✕
        </button>
      </div>

      <div className="graph-info-panel__body">
        {/* ── Context Lens section ── */}
        {snapshot ? (
          <div className="graph-info-section">
            <p className="graph-info-section__label">Workspace Status</p>
            <div className="info-grid">
              <div className="info-row">
                <span className="info-label">Snapshot</span>
                <span className="info-value">{snapshot.snapshot_version}</span>
              </div>
              <div className="info-row">
                <span className="info-label">Last audit</span>
                <span className="info-value">{snapshot.last_audit_seq}</span>
              </div>
              <div className="info-row">
                <span className="info-label">Current gate</span>
                <span className="info-value">{snapshot.tree_state.current_gate_id ?? "—"}</span>
              </div>
              <div className="info-row">
                <span className="info-label">Open Q's</span>
                <span className="info-value">{unresolved}</span>
              </div>
              <div className="info-row">
                <span className="info-label">Assumptions</span>
                <span className="info-value">{assumptions.length}</span>
              </div>
              <div className="info-row">
                <span className="info-label">Pending recon</span>
                <span className="info-value">{pendingRecon}</span>
              </div>
              <div className="info-row">
                <span className="info-label">Deferred</span>
                <span className="info-value">{deferredItems.length}</span>
              </div>
              <div className="info-row">
                <span className="info-label">Total nodes</span>
                <span className="info-value">{nodeRegistry.length}</span>
              </div>
            </div>
          </div>
        ) : null}

        {/* ── Node Detail section ── */}
        {node ? (
          <div className="graph-info-section">
            <p className="graph-info-section__label">Node</p>
            <div className="info-grid">
              <div className="info-row">
                <span className="info-label">ID</span>
                <span className="info-value is-id">{node.id}</span>
              </div>
              <div className="info-row">
                <span className="info-label">Status</span>
                <span className="info-value">{status}</span>
              </div>
              <div className="info-row">
                <span className="info-label">Alias</span>
                <span className="info-value">{statusAlias}</span>
              </div>
              <div className="info-row">
                <span className="info-label">Type</span>
                <span className="info-value">{node.type}</span>
              </div>
              <div className="info-row">
                <span className="info-label">Transition</span>
                <span className="info-value">{node.transition_type}</span>
              </div>
              <div className="info-row">
                <span className="info-label">Planning</span>
                <span className="info-value">{planningMode}</span>
              </div>
              <div className="info-row">
                <span className="info-label">Current</span>
                <span className="info-value is-id">{currentNodeId ?? "—"}</span>
              </div>
            </div>

            <label className="label-field" style={{ marginTop: 10 }}>
              Prompt
              <textarea
                value={promptDraft}
                onChange={(e) => setPromptDraft(e.target.value)}
                rows={4}
              />
            </label>
            <div className="inline-actions" style={{ marginTop: 6 }}>
              <button
                type="button"
                disabled={isSavingPrompt || isSuperseded || isPreviewMode}
                onClick={() => {
                  if (!node) {
                    return;
                  }
                  void onSavePrompt(node.id, promptDraft);
                }}
              >
                {isSavingPrompt ? "Saving…" : "Save Prompt"}
              </button>
            </div>

            {canSplit || canFinish ? (
              <div className="inline-actions" style={{ marginTop: 8 }}>
                {canSplit ? (
                  <>
                    <button
                      type="button"
                      onClick={() => {
                        if (!node) {
                          return;
                        }
                        void onSplitNode(node.id, "walking_skeleton", promptDraft);
                      }}
                      disabled={splitLoadingMode !== null}
                    >
                      {splitLoadingMode === "walking_skeleton" ? "Splitting WS..." : "Walking Skeleton"}
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        if (!node) {
                          return;
                        }
                        void onSplitNode(node.id, "slice", promptDraft);
                      }}
                      disabled={splitLoadingMode !== null}
                    >
                      {splitLoadingMode === "slice" ? "Splitting Slice..." : "Slice"}
                    </button>
                  </>
                ) : null}
                {canFinish ? (
                  <button
                    type="button"
                    onClick={() => {
                      if (!node) {
                        return;
                      }
                      void onFinishTask(node.id, finishPromptOverride);
                    }}
                    disabled={isPlanning}
                  >
                    {isPlanning ? "Finishing..." : "Finish Task"}
                  </button>
                ) : null}
              </div>
            ) : null}
            {!canFinish && hasActiveChildren && !isSuperseded && !isPreviewMode ? (
              <p className="hint-warning">Finish is disabled while this node has active children.</p>
            ) : null}

            {canPlanReplan ? (
              <div className="inline-actions" style={{ marginTop: 8 }}>
                <button
                  type="button"
                  onClick={() => {
                    if (!node) {
                      return;
                    }
                    void onPlanGates(node.id);
                  }}
                  disabled={isPlanning}
                >
                  {isPlanning ? "Planning…" : "Plan Gates"}
                </button>
              </div>
            ) : null}

            {/* Gate plan */}
            <p className="section-label" style={{ marginTop: 10 }}>Gate Plan</p>
            {gatePlan.length === 0 ? (
              <p style={{ margin: 0, fontSize: 12, color: "var(--color-text-tertiary)" }}>No gates planned.</p>
            ) : (
              <ul className="simple-list">
                {(gatePlan as Array<{ gate_id: string; title: string; status: string }>).map((gate) => (
                  <li key={gate.gate_id}>{gate.gate_id} — {gate.title} ({gate.status})</li>
                ))}
              </ul>
            )}

            {/* Split warnings */}
            {splitWarnings.length > 0 ? (
              <div>
                <p className="section-label">Split Warnings</p>
                <ul className="simple-list">
                  {splitWarnings.map((w: SplitWarning, i) => (
                    <li key={`${w.code}-${i}`}>{w.code}: {w.message}</li>
                  ))}
                </ul>
                {canRetrySplit ? (
                  <button type="button" onClick={() => void onRetrySplit()}>Retry split</button>
                ) : null}
              </div>
            ) : null}

            {/* Status hints */}
            {status === "closed" ? (
              <p className="hint-warning">Node is closed. Use Version History to restore older state.</p>
            ) : null}
            {isSuperseded ? (
              <p className="hint-warning">This node is superseded and kept for history only.</p>
            ) : null}
            {status === "needs_replan" ? (
              <p className="hint-warning">Plan gates before running: this node is `needs_replan`.</p>
            ) : null}
            {status === "locked" ? (
              <p className="hint-warning">Node is locked and not actionable yet.</p>
            ) : null}
          </div>
        ) : (
          <p style={{ padding: "12px 0", color: "var(--color-text-tertiary)" }}>Select a node to view details.</p>
        )}
      </div>
    </div>
  );
}
