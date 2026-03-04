import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { ApiError, api } from "../client";
import type {
  AuditEvent,
  NodeRecord,
  ProjectSummary,
  Snapshot,
  SplitWarning,
  VersionIndex,
} from "../contracts";
import { applyIncomingEvent, initialWsState } from "../store";
import { createSseManager, type SseStatus } from "../sseManager";
import { resolveSelectedNodeId } from "../selection";
import { WorkflowGraph } from "../features/graph/WorkflowGraph";
import { ReconfirmationPanel } from "../features/reconfirmation/ReconfirmationPanel";
import { VersionNavigator } from "../features/version-navigator/VersionNavigator";

function makeIdempotencyKey(): string {
  return `idem-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

const NEW_PROJECT_OPTION = "__new_project__";

function statusAlias(status: string): string {
  if (status === "running") {
    return "active";
  }
  if (status === "closed") {
    return "done";
  }
  if (status === "blocked") {
    return "failed";
  }
  return "pending";
}

function toUserError(error: unknown): string {
  if (error instanceof ApiError) {
    if (
      error.status === 400 &&
      typeof error.detail === "string" &&
      error.detail.includes("requires plan-gates")
    ) {
      return "Node requires replan. Run Plan Gates first.";
    }
    if (
      error.status === 400 &&
      typeof error.detail === "string" &&
      error.detail.includes("active children")
    ) {
      return "Select a leaf node to execute Finish actions.";
    }
    if (error.status === 409 && typeof error.detail === "object" && error.detail !== null) {
      const detail = error.detail as {
        running_gate_id?: string;
        reason?: string;
        blocking_child_ids?: string[];
        blocking_action?: string;
        blocking_node_id?: string;
        retry_hint?: string;
      };
      if (detail.reason === "resplit_blocked_running_descendant") {
        const ids = Array.isArray(detail.blocking_child_ids) ? detail.blocking_child_ids.join(", ") : "";
        return `Cannot re-split while running descendants exist${ids ? `: ${ids}` : ""}.`;
      }
      if (detail.reason === "mutation_in_progress") {
        const action = detail.blocking_action ?? "mutation";
        const nodeInfo = detail.blocking_node_id ? ` on ${detail.blocking_node_id}` : "";
        return `Another ${action} is in progress${nodeInfo}.`;
      }
      const runningGateId = detail.running_gate_id;
      const reason = detail.reason;
      return `Gate run conflict${runningGateId ? ` (running: ${runningGateId})` : ""}${reason ? `: ${reason}` : ""}.`;
    }
    return error.message;
  }
  return String(error);
}

function findNode(nodes: NodeRecord[], nodeId: string | null): NodeRecord | null {
  if (!nodeId) {
    return null;
  }
  return nodes.find((node) => node.id === nodeId) ?? null;
}

function hasActiveChildren(nodes: NodeRecord[], nodeId: string | null): boolean {
  if (!nodeId) {
    return false;
  }
  const node = nodes.find((item) => item.id === nodeId);
  if (!node || !Array.isArray(node.children_ids)) {
    return false;
  }
  const nodeById = new Map(nodes.map((item) => [item.id, item]));
  for (const childId of node.children_ids) {
    const child = nodeById.get(childId);
    if (!child) {
      continue;
    }
    if (child.is_superseded) {
      continue;
    }
    return true;
  }
  return false;
}

// ─── Theme definitions ────────────────────────────────────────────────────
const THEMES = [
  { id: "warm-earth", label: "Warm Earth", swatch: "#b34e12" },
  { id: "slate", label: "Slate Pro", swatch: "#2d55b8" },
  { id: "forest", label: "Forest", swatch: "#1e6b45" },
  { id: "obsidian", label: "Obsidian", swatch: "#f0956a" },
  { id: "amethyst", label: "Amethyst", swatch: "#6340bf" },
] as const;
type ThemeId = typeof THEMES[number]["id"];

export function App() {
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<string>("");
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [wsState, setWsState] = useState(initialWsState);
  const [logs, setLogs] = useState<string[]>([]);
  const [sseStatus, setSseStatus] = useState<SseStatus>("disconnected");
  const [errorBanner, setErrorBanner] = useState<string>("");
  const [versionIndex, setVersionIndex] = useState<VersionIndex | null>(null);
  const [isPreviewMode, setIsPreviewMode] = useState(false);
  const [previewVersionId, setPreviewVersionId] = useState<string | null>(null);
  const [staleWhilePreview, setStaleWhilePreview] = useState(false);
  const [showSuperseded, setShowSuperseded] = useState(false);
  const [collapseOverrides, setCollapseOverrides] = useState<Record<string, boolean>>({});
  const [isGraphFullscreen, setIsGraphFullscreen] = useState(false);

  // Theme
  const [theme, setTheme] = useState<ThemeId>(() => {
    return (window.localStorage.getItem("planningtree.theme") as ThemeId) ?? "warm-earth";
  });

  const [isCreatingNode, setIsCreatingNode] = useState(false);
  const [planningNodeId, setPlanningNodeId] = useState<string | null>(null);
  const [isRunningGate, setIsRunningGate] = useState(false);
  const [isRollingBack, setIsRollingBack] = useState(false);
  const [isResettingProject, setIsResettingProject] = useState(false);
  const [splitLoadingMode, setSplitLoadingMode] = useState<"walking_skeleton" | "slice" | null>(
    null
  );
  const [isSavingPrompt, setIsSavingPrompt] = useState(false);
  const [lastSplitMode, setLastSplitMode] = useState<"walking_skeleton" | "slice" | null>(null);
  const [splitWarnings, setSplitWarnings] = useState<SplitWarning[]>([]);

  const [newProjectName, setNewProjectName] = useState("WS v1 Demo");
  const [workspaceRoot, setWorkspaceRoot] = useState(() => {
    const fromEnv = (import.meta.env.VITE_DEFAULT_WORKSPACE_ROOT ?? "") as string;
    if (typeof window === "undefined") {
      return fromEnv;
    }
    return window.localStorage.getItem("planningtree.workspaceRoot") ?? fromEnv;
  });
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const previewModeRef = useRef(false);
  const isCreatingNewProject = selectedProjectId === "";

  const currentNodeId = snapshot?.tree_state.current_node_id ?? null;
  const nodes = Array.isArray(snapshot?.tree_state?.node_registry)
    ? snapshot.tree_state.node_registry
    : [];

  const handleToggleCollapse = useCallback(
    (nodeId: string) => {
      const node = nodes.find((item) => item.id === nodeId);
      if (!node) {
        return;
      }
      setCollapseOverrides((prev) => {
        const hasOverride = Object.prototype.hasOwnProperty.call(prev, nodeId);
        const current = hasOverride ? prev[nodeId] : node.status === "locked" || node.status === "closed";
        return {
          ...prev,
          [nodeId]: !current,
        };
      });
    },
    [nodes]
  );

  const effectiveSelectedNodeId = useMemo(() => {
    if (!snapshot) {
      return null;
    }
    return resolveSelectedNodeId(nodes, selectedNodeId, currentNodeId);
  }, [snapshot, selectedNodeId, currentNodeId, nodes]);

  const selectedNode = useMemo(
    () => findNode(nodes, effectiveSelectedNodeId),
    [nodes, effectiveSelectedNodeId]
  );
  const selectedNodeHasActiveChildren = useMemo(
    () => hasActiveChildren(nodes, selectedNode?.id ?? null),
    [nodes, selectedNode?.id]
  );

  const reconfirmations = Array.isArray(snapshot?.working_layer?.pending_plan_reconfirmations)
    ? snapshot.working_layer.pending_plan_reconfirmations
    : [];

  useEffect(() => {
    previewModeRef.current = isPreviewMode;
  }, [isPreviewMode]);

  // Apply theme to root element
  useEffect(() => {
    const root = document.documentElement;
    if (theme === "warm-earth") {
      root.removeAttribute("data-theme");
    } else {
      root.setAttribute("data-theme", theme);
    }
    window.localStorage.setItem("planningtree.theme", theme);
  }, [theme]);

  // Escape key to exit fullscreen graph
  useEffect(() => {
    if (!isGraphFullscreen) return;
    const handler = (e: KeyboardEvent) => {
      if (e.key === "Escape") setIsGraphFullscreen(false);
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [isGraphFullscreen]);


  useEffect(() => {
    if (effectiveSelectedNodeId && effectiveSelectedNodeId !== selectedNodeId) {
      setSelectedNodeId(effectiveSelectedNodeId);
    }
  }, [effectiveSelectedNodeId, selectedNodeId]);

  useEffect(() => {
    if (nodes.length === 0) {
      setCollapseOverrides({});
      return;
    }
    setCollapseOverrides((prev) => {
      const nodeIds = new Set(nodes.map((node) => node.id));
      let changed = false;
      const next: Record<string, boolean> = {};
      for (const [nodeId, collapsed] of Object.entries(prev)) {
        if (nodeIds.has(nodeId)) {
          next[nodeId] = collapsed;
        } else {
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [nodes]);

  useEffect(() => {
    setSplitWarnings([]);
    setLastSplitMode(null);
  }, [effectiveSelectedNodeId]);

  function appendLog(entry: unknown) {
    const rendered = typeof entry === "string" ? entry : JSON.stringify(entry, null, 2);
    setLogs((prev) => [...prev, rendered]);
  }

  async function refreshProjects() {
    const list = await api.listProjects();
    setProjects(list);
    if (!selectedProjectId && list.length > 0) {
      setSelectedProjectId(list[0].project_id);
      if (!workspaceRoot.trim() && list[0].workspace_root) {
        setWorkspaceRoot(list[0].workspace_root);
      }
    }
  }

  useEffect(() => {
    if (typeof window === "undefined") {
      return;
    }
    window.localStorage.setItem("planningtree.workspaceRoot", workspaceRoot);
  }, [workspaceRoot]);

  async function refreshSnapshot(projectId: string) {
    const data = await api.getSnapshot(projectId);
    setSnapshot(data);
    setWsState((state) => ({ ...state, lastSeq: Math.max(state.lastSeq, data.last_audit_seq) }));
    return data;
  }

  async function refreshVersions(projectId: string) {
    const data = await api.listVersions(projectId);
    setVersionIndex(data);
    return data;
  }

  useEffect(() => {
    refreshProjects().catch((error) => {
      const message = toUserError(error);
      setErrorBanner(message);
      appendLog(message);
    });
  }, []);

  useEffect(() => {
    if (!selectedProjectId) {
      setSnapshot(null);
      setVersionIndex(null);
      setWsState(initialWsState);
      setSseStatus("disconnected");
      setIsPreviewMode(false);
      setPreviewVersionId(null);
      setStaleWhilePreview(false);
      setCollapseOverrides({});
      return;
    }
    setWsState(initialWsState);
    setSnapshot(null);
    setVersionIndex(null);
    setSelectedNodeId(null);
    setSplitWarnings([]);
    setLastSplitMode(null);
    setIsPreviewMode(false);
    setPreviewVersionId(null);
    setStaleWhilePreview(false);
    setCollapseOverrides({});

    const manager = createSseManager({
      initialSeq: 0,
      fetchSnapshot: () => refreshSnapshot(selectedProjectId),
      eventsUrl: (fromSeq) => api.eventsUrl(selectedProjectId, fromSeq),
      onSnapshot: (nextSnapshot) => {
        if (previewModeRef.current) {
          setStaleWhilePreview(true);
          return;
        }
        setSnapshot(nextSnapshot);
        setWsState((state) => ({
          ...state,
          lastSeq: Math.max(state.lastSeq, nextSnapshot.last_audit_seq),
        }));
        void refreshVersions(selectedProjectId).catch(() => undefined);
      },
      onEvent: (event: AuditEvent) => {
        if (previewModeRef.current) {
          setStaleWhilePreview(true);
          return;
        }
        setWsState((state) => applyIncomingEvent(state, event));
        void refreshSnapshot(selectedProjectId)
          .then(() => refreshVersions(selectedProjectId))
          .catch(() => undefined);
      },
      onStatus: setSseStatus,
    });

    manager.start();
    return () => manager.stop();
  }, [selectedProjectId]);

  async function withErrorBoundary(action: () => Promise<void>) {
    setErrorBanner("");
    try {
      await action();
    } catch (error) {
      const message = toUserError(error);
      setErrorBanner(message);
      appendLog(message);
    }
  }

  async function handleCreateProject() {
    await withErrorBoundary(async () => {
      const normalizedName = newProjectName.trim();
      if (!normalizedName) {
        throw new Error("project name is required");
      }
      if (!workspaceRoot.trim()) {
        throw new Error("workspace_root is required");
      }
      const result = await api.createProject({
        name: normalizedName,
        workspace_root: workspaceRoot,
        root_prompt: normalizedName,
        root_context: {},
      });
      setSelectedProjectId(result.project_id);
      await refreshProjects();
      await refreshSnapshot(result.project_id);
      await refreshVersions(result.project_id);
    });
  }

  async function handleCreateNode() {
    if (!selectedProjectId) return;
    await withErrorBoundary(async () => {
      setIsCreatingNode(true);
      const parentId = selectedNode?.id ?? currentNodeId ?? "NODE_ROOT";
      const result = await api.createNode(selectedProjectId, {
        parent_id: parentId,
        node_type: "task",
        goal_parse: { what: "Legacy manual node", why: "Manual add" },
        transition_type: "DEEPEN",
        planning_mode: null,
      });
      setSelectedNodeId(result.node_id);
      await refreshSnapshot(selectedProjectId);
    });
    setIsCreatingNode(false);
  }

  async function handleSaveNodePrompt(prompt: string) {
    if (!selectedProjectId || !selectedNode) return;
    await withErrorBoundary(async () => {
      setIsSavingPrompt(true);
      await api.updateNodePrompt(selectedProjectId, selectedNode.id, prompt);
      await refreshSnapshot(selectedProjectId);
      await refreshVersions(selectedProjectId);
    });
    setIsSavingPrompt(false);
  }

  async function handleSplit(mode: "walking_skeleton" | "slice", promptOverride?: string) {
    if (!selectedProjectId || !selectedNode || isPreviewMode) return;
    const requiresConfirm = selectedNodeHasActiveChildren;
    if (requiresConfirm) {
      const approved =
        typeof window !== "undefined" && typeof window.confirm === "function"
          ? window.confirm(
            "This will replace current children. Previous tree remains in version history. Continue?"
          )
          : true;
      if (!approved) {
        return;
      }
    }
    await withErrorBoundary(async () => {
      setSplitLoadingMode(mode);
      const output = await api.splitNode(
        selectedProjectId,
        selectedNode.id,
        mode,
        promptOverride,
        requiresConfirm
      );
      setSplitWarnings(Array.isArray(output.split_warnings) ? output.split_warnings : []);
      setLastSplitMode(mode);
      appendLog(output);
      const nextSnapshot = await refreshSnapshot(selectedProjectId);
      await refreshVersions(selectedProjectId);
      const created = Array.isArray(output.created_node_ids) ? output.created_node_ids : [];
      if (created.length > 0) {
        const byId = new Map(nextSnapshot.tree_state.node_registry.map((item) => [item.id, item]));
        const firstActionable = created.find((id) => {
          const node = byId.get(id);
          return node && !node.is_superseded && node.status !== "locked";
        });
        setSelectedNodeId(firstActionable ?? created[0]);
      }
    });
    setSplitLoadingMode(null);
  }

  async function handleRetrySplit() {
    if (!lastSplitMode || !selectedNode) return;
    const promptOverride =
      selectedNode.prompt ??
      (typeof selectedNode.goal_parse?.what === "string" ? selectedNode.goal_parse.what : undefined);
    await handleSplit(lastSplitMode, promptOverride);
  }

  async function handlePlanGates(nodeId?: string) {
    if (!selectedProjectId || isPreviewMode) return;
    const targetNodeId = nodeId ?? selectedNode?.id;
    if (!targetNodeId) return;
    await withErrorBoundary(async () => {
      setPlanningNodeId(targetNodeId);
      const output = await api.planGates(selectedProjectId, targetNodeId);
      if (output.resolved_reconfirmation_ids?.length) {
        appendLog(output);
      }
      await refreshSnapshot(selectedProjectId);
      setSelectedNodeId(targetNodeId);
    });
    setPlanningNodeId(null);
  }

  async function handleRunFirstGate() {
    if (!selectedProjectId || !selectedNode || isPreviewMode) return;
    await withErrorBoundary(async () => {
      setIsRunningGate(true);
      const gateId = selectedNode.gate_plan?.[0]?.gate_id ?? "GATE_01";
      const output = await api.runGate(
        selectedProjectId,
        selectedNode.id,
        gateId,
        makeIdempotencyKey()
      );
      appendLog(output);
      await refreshSnapshot(selectedProjectId);
    });
    setIsRunningGate(false);
  }

  async function handleRollback() {
    if (!selectedProjectId || !snapshot?.tree_state.current_gate_id || isPreviewMode) return;
    const targetGateId = snapshot.tree_state.current_gate_id;
    await withErrorBoundary(async () => {
      setIsRollingBack(true);
      const output = await api.rollback(selectedProjectId, targetGateId);
      appendLog(output);
      await refreshSnapshot(selectedProjectId);
      await refreshVersions(selectedProjectId);
    });
    setIsRollingBack(false);
  }

  async function handleResetProject() {
    if (!selectedProjectId || isPreviewMode) return;
    await withErrorBoundary(async () => {
      setIsResettingProject(true);
      const output = await api.resetProject(selectedProjectId);
      appendLog(output);
      setSelectedNodeId("NODE_ROOT");
      setSplitWarnings([]);
      await refreshSnapshot(selectedProjectId);
      await refreshVersions(selectedProjectId);
    });
    setIsResettingProject(false);
  }

  async function handleFinishTask() {
    if (!selectedProjectId || !selectedNode || isPreviewMode) {
      return;
    }
    await withErrorBoundary(async () => {
      setPlanningNodeId(selectedNode.id);
      const output = await api.closeNode(selectedProjectId, selectedNode.id);
      appendLog(output);
      await refreshSnapshot(selectedProjectId);
      await refreshVersions(selectedProjectId);
    });
    setPlanningNodeId(null);
  }

  async function handlePreviewVersion(versionId: string) {
    if (!selectedProjectId) {
      return;
    }
    await withErrorBoundary(async () => {
      const versionSnapshot = await api.getVersionSnapshot(selectedProjectId, versionId);
      setSnapshot(versionSnapshot);
      setPreviewVersionId(versionId);
      setIsPreviewMode(true);
      setStaleWhilePreview(false);
    });
  }

  async function handleReturnToLive() {
    if (!selectedProjectId) {
      return;
    }
    await withErrorBoundary(async () => {
      setIsPreviewMode(false);
      setPreviewVersionId(null);
      setStaleWhilePreview(false);
      await refreshSnapshot(selectedProjectId);
      await refreshVersions(selectedProjectId);
    });
  }

  async function handleRestoreVersion(versionId: string) {
    if (!selectedProjectId || isPreviewMode) {
      return;
    }
    await withErrorBoundary(async () => {
      const output = await api.restoreVersion(selectedProjectId, versionId);
      appendLog(output);
      await refreshSnapshot(selectedProjectId);
      await refreshVersions(selectedProjectId);
      setPreviewVersionId(null);
      setStaleWhilePreview(false);
    });
  }

  const selectedNodeNeedsReplan = selectedNode?.status === "needs_replan";
  const selectedProject = projects.find((item) => item.project_id === selectedProjectId) ?? null;
  const branchChips = [
    "main",
    selectedProject ? selectedProject.name : "no-project",
    selectedNode ? statusAlias(selectedNode.status) : "idle",
  ];
  const selectedStatusAlias = statusAlias(selectedNode?.status ?? "draft");

  return (
    <div className="workspace-page">
      <header className="topbar">
        <h1><span className="brand-name">PlanningTree</span><span className="brand-sub">WS v1</span></h1>
        <div className="inline-actions">
          {/* Theme switcher */}
          <div className="theme-switcher" title="Switch theme">
            {THEMES.map((t) => (
              <button
                key={t.id}
                type="button"
                className={`theme-swatch${theme === t.id ? " is-active" : ""}`}
                title={t.label}
                style={{ backgroundColor: t.swatch, color: t.swatch }}
                onClick={() => setTheme(t.id)}
              />
            ))}
          </div>
          <span data-testid="sse-status" className={`status-dot status-${sseStatus}`}>
            SSE: {sseStatus}
          </span>
          <button onClick={() => void refreshProjects()}>Refresh Projects</button>
        </div>
      </header>

      {errorBanner ? (
        <section className="panel error-banner" data-testid="error-banner">
          {errorBanner}
        </section>
      ) : null}

      <section className="panel control-rack">
        <div className="rack-row">
          <label>
            Selected Project
            <select
              value={selectedProjectId || NEW_PROJECT_OPTION}
              onChange={(e) => {
                const nextProjectId =
                  e.target.value === NEW_PROJECT_OPTION ? "" : e.target.value;
                setSelectedProjectId(nextProjectId);
                const match = projects.find((item) => item.project_id === nextProjectId);
                if (match?.workspace_root) {
                  setWorkspaceRoot(match.workspace_root);
                }
              }}
            >
              <option value={NEW_PROJECT_OPTION}>+ New project</option>
              {projects.map((project) => (
                <option key={project.project_id} value={project.project_id}>
                  {project.name}
                </option>
              ))}
            </select>
          </label>
          {isCreatingNewProject ? (
            <label>
              Project Name
              <input value={newProjectName} onChange={(e) => setNewProjectName(e.target.value)} />
            </label>
          ) : null}
        </div>
        <div className="rack-actions">
          {isCreatingNewProject ? <button className="btn-primary" onClick={handleCreateProject}>Create Project</button> : null}
          <button onClick={handleCreateNode} disabled={!selectedProjectId || isCreatingNode || isPreviewMode}>
            {isCreatingNode ? "Creating..." : "Create Node"}
          </button>
          <button
            className="btn-primary"
            onClick={() => void handlePlanGates()}
            disabled={!selectedProjectId || !selectedNode || planningNodeId !== null || isPreviewMode}
          >
            {planningNodeId ? "Planning..." : "Plan Gates"}
          </button>
          <button
            className="btn-primary"
            onClick={() => void handleRunFirstGate()}
            disabled={!selectedProjectId || !selectedNode || isRunningGate || isPreviewMode}
          >
            {isRunningGate ? "Running Gate..." : "Run First Gate"}
          </button>
          <button
            onClick={handleRollback}
            disabled={!snapshot?.tree_state.current_gate_id || isRollingBack || isPreviewMode}
          >
            {isRollingBack ? "Rolling Back..." : "Rollback Current Gate"}
          </button>
          <button onClick={handleResetProject} disabled={!selectedProjectId || isResettingProject || isPreviewMode}>
            {isResettingProject ? "Resetting..." : "Reset Project"}
          </button>
        </div>
        {isRunningGate ? <p data-testid="action-loading-run-gate">Running gate request...</p> : null}
        {isPreviewMode ? <p className="hint-warning">Preview mode: mutation actions are disabled.</p> : null}
        {selectedNodeNeedsReplan ? (
          <p className="hint-warning">Selected node is `needs_replan`; run Plan Gates first.</p>
        ) : null}
      </section>

      <main className="workspace-shell">
        <section className={`tree-panel${isGraphFullscreen ? " tree-panel--fullscreen" : ""}`}>
          <div className="tree-panel-header">
            <h2>Conversation Tree</h2>
            <div className="branch-chips">
              {branchChips.map((chip) => (
                <span key={chip} className="chip">
                  {chip}
                </span>
              ))}
            </div>
            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <span className="nodes-pill">{nodes.length} nodes</span>
              <button
                type="button"
                className="graph-fullscreen-btn"
                title={isGraphFullscreen ? "Exit fullscreen (Esc)" : "Expand graph to fullscreen"}
                aria-label={isGraphFullscreen ? "Exit fullscreen" : "Fullscreen"}
                onClick={() => setIsGraphFullscreen((v) => !v)}
              >
                {isGraphFullscreen ? (
                  /* collapse icon */
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
                    <polyline points="4 14 10 14 10 20" />
                    <polyline points="20 10 14 10 14 4" />
                    <line x1="10" y1="14" x2="3" y2="21" />
                    <line x1="21" y1="3" x2="14" y2="10" />
                  </svg>
                ) : (
                  /* expand icon */
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
                    <polyline points="15 3 21 3 21 9" />
                    <polyline points="9 21 3 21 3 15" />
                    <line x1="21" y1="3" x2="14" y2="10" />
                    <line x1="3" y1="21" x2="10" y2="14" />
                  </svg>
                )}
              </button>
            </div>
          </div>
          <div className="panel-toolbar">
            <button type="button" onClick={() => setShowSuperseded((value) => !value)}>
              {showSuperseded ? "Hide superseded" : "Show superseded"}
            </button>
          </div>
          <WorkflowGraph
            nodes={nodes}
            currentNodeId={currentNodeId}
            selectedNodeId={effectiveSelectedNodeId}
            onNodeClick={(nodeId) => setSelectedNodeId(nodeId)}
            collapseOverrides={collapseOverrides}
            onToggleCollapse={handleToggleCollapse}
            onVisibleSelectionFallback={(nodeId) => {
              if (nodeId !== selectedNodeId) {
                setSelectedNodeId(nodeId);
              }
            }}
            showSuperseded={showSuperseded}
            isFullscreen={isGraphFullscreen}
            snapshot={snapshot}
            splitWarnings={splitWarnings}
            splitLoadingMode={splitLoadingMode}
            isSavingPrompt={isSavingPrompt}
            planningNodeId={planningNodeId}
            isPreviewMode={isPreviewMode}
            onSplitNode={async (mode, promptOverride) => {
              await handleSplit(mode, promptOverride);
            }}
            onPlanGates={async () => {
              await handlePlanGates();
            }}
            onFinishTask={handleFinishTask}
            onSavePrompt={handleSaveNodePrompt}
            onRetrySplit={handleRetrySplit}
          />
        </section>

      </main>

      <VersionNavigator
        versionIndex={versionIndex}
        isPreviewMode={isPreviewMode}
        previewVersionId={previewVersionId}
        staleWhilePreview={staleWhilePreview}
        onPreviewVersion={handlePreviewVersion}
        onRestoreVersion={handleRestoreVersion}
        onReturnToLive={handleReturnToLive}
      />

      <ReconfirmationPanel
        reconfirmations={reconfirmations}
        onSelectNode={(nodeId) => setSelectedNodeId(nodeId)}
        onReplanNode={async (nodeId) => {
          await handlePlanGates(nodeId);
        }}
        planningNodeId={planningNodeId}
      />

      <section className="debug-grid">
        <section className="panel">
          <h3>Events ({wsState.events.length})</h3>
          <pre className="log-box">{JSON.stringify(wsState.events.slice(-10), null, 2)}</pre>
        </section>
        <section className="panel">
          <h3>Action Logs</h3>
          <pre className="log-box">{logs.join("\n")}</pre>
        </section>
      </section>
    </div>
  );
}
