import React, { useEffect, useMemo, useState } from "react";

import { ApiError, api } from "../client";
import type { AuditEvent, NodeRecord, ProjectSummary, Snapshot, SplitWarning } from "../contracts";
import { applyIncomingEvent, initialWsState } from "../store";
import { createSseManager, type SseStatus } from "../sseManager";
import { resolveSelectedNodeId } from "../selection";
import { ContextLens } from "../features/context-lens/ContextLens";
import { WorkflowGraph } from "../features/graph/WorkflowGraph";
import { NodeDetailPanel } from "../features/node-detail/NodeDetailPanel";
import { ReconfirmationPanel } from "../features/reconfirmation/ReconfirmationPanel";

function makeIdempotencyKey(): string {
  return `idem-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function parseRootContextInput(value: string): Record<string, unknown> {
  const trimmed = value.trim();
  if (!trimmed) {
    return {};
  }
  try {
    const parsed = JSON.parse(trimmed);
    if (typeof parsed === "object" && parsed !== null && !Array.isArray(parsed)) {
      return parsed as Record<string, unknown>;
    }
  } catch {
    // Fallback below.
  }
  return { notes: trimmed };
}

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
      };
      if (detail.reason === "resplit_blocked_running_or_closed") {
        const ids = Array.isArray(detail.blocking_child_ids) ? detail.blocking_child_ids.join(", ") : "";
        return `Cannot re-split while running/closed children exist${ids ? `: ${ids}` : ""}.`;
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

export function App() {
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<string>("");
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [wsState, setWsState] = useState(initialWsState);
  const [logs, setLogs] = useState<string[]>([]);
  const [sseStatus, setSseStatus] = useState<SseStatus>("disconnected");
  const [errorBanner, setErrorBanner] = useState<string>("");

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
  const [rootPrompt, setRootPrompt] = useState("Create task -> plan -> run 1 gate");
  const [rootContextInput, setRootContextInput] = useState('{"why":"Prove WS v1 flow"}');
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);

  const currentNodeId = snapshot?.tree_state.current_node_id ?? null;
  const nodes = Array.isArray(snapshot?.tree_state?.node_registry)
    ? snapshot.tree_state.node_registry
    : [];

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

  const reconfirmations = Array.isArray(snapshot?.working_layer?.pending_plan_reconfirmations)
    ? snapshot.working_layer.pending_plan_reconfirmations
    : [];

  useEffect(() => {
    if (effectiveSelectedNodeId && effectiveSelectedNodeId !== selectedNodeId) {
      setSelectedNodeId(effectiveSelectedNodeId);
    }
  }, [effectiveSelectedNodeId, selectedNodeId]);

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
      setWsState(initialWsState);
      setSseStatus("disconnected");
      return;
    }
    setWsState(initialWsState);
    setSnapshot(null);
    setSelectedNodeId(null);
    setSplitWarnings([]);
    setLastSplitMode(null);

    const manager = createSseManager({
      initialSeq: 0,
      fetchSnapshot: () => refreshSnapshot(selectedProjectId),
      eventsUrl: (fromSeq) => api.eventsUrl(selectedProjectId, fromSeq),
      onSnapshot: (nextSnapshot) => {
        setSnapshot(nextSnapshot);
        setWsState((state) => ({
          ...state,
          lastSeq: Math.max(state.lastSeq, nextSnapshot.last_audit_seq),
        }));
      },
      onEvent: (event: AuditEvent) => {
        setWsState((state) => applyIncomingEvent(state, event));
        void refreshSnapshot(selectedProjectId).catch(() => undefined);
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
      if (!workspaceRoot.trim()) {
        throw new Error("workspace_root is required");
      }
      if (!rootPrompt.trim()) {
        throw new Error("root_prompt is required");
      }
      const result = await api.createProject({
        name: newProjectName,
        workspace_root: workspaceRoot,
        root_prompt: rootPrompt,
        root_context: parseRootContextInput(rootContextInput),
      });
      setSelectedProjectId(result.project_id);
      await refreshProjects();
      await refreshSnapshot(result.project_id);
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
    });
    setIsSavingPrompt(false);
  }

  async function handleSplit(mode: "walking_skeleton" | "slice", promptOverride?: string) {
    if (!selectedProjectId || !selectedNode) return;
    await withErrorBoundary(async () => {
      setSplitLoadingMode(mode);
      const output = await api.splitNode(selectedProjectId, selectedNode.id, mode, promptOverride);
      setSplitWarnings(Array.isArray(output.split_warnings) ? output.split_warnings : []);
      setLastSplitMode(mode);
      appendLog(output);
      await refreshSnapshot(selectedProjectId);
      const created = Array.isArray(output.created_node_ids) ? output.created_node_ids : [];
      if (created.length > 0) {
        setSelectedNodeId(created[0]);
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
    if (!selectedProjectId) return;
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
    if (!selectedProjectId || !selectedNode) return;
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
    if (!selectedProjectId || !snapshot?.tree_state.current_gate_id) return;
    const targetGateId = snapshot.tree_state.current_gate_id;
    await withErrorBoundary(async () => {
      setIsRollingBack(true);
      const output = await api.rollback(selectedProjectId, targetGateId);
      appendLog(output);
      await refreshSnapshot(selectedProjectId);
    });
    setIsRollingBack(false);
  }

  async function handleResetProject() {
    if (!selectedProjectId) return;
    await withErrorBoundary(async () => {
      setIsResettingProject(true);
      const output = await api.resetProject(selectedProjectId);
      appendLog(output);
      setSelectedNodeId("NODE_ROOT");
      setSplitWarnings([]);
      await refreshSnapshot(selectedProjectId);
    });
    setIsResettingProject(false);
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
        <h1>PlanningTree WS v1</h1>
        <div className="inline-actions">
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
              value={selectedProjectId}
              onChange={(e) => {
                const nextProjectId = e.target.value;
                setSelectedProjectId(nextProjectId);
                const match = projects.find((item) => item.project_id === nextProjectId);
                if (match?.workspace_root) {
                  setWorkspaceRoot(match.workspace_root);
                }
              }}
            >
              <option value="">Select project</option>
              {projects.map((project) => (
                <option key={project.project_id} value={project.project_id}>
                  {project.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            Selected Node
            <select
              value={effectiveSelectedNodeId ?? ""}
              onChange={(e) => setSelectedNodeId(e.target.value || null)}
              disabled={!nodes.length}
            >
              <option value="">Select node</option>
              {nodes.map((node) => (
                <option key={node.id} value={node.id}>
                  {node.id}
                </option>
              ))}
            </select>
          </label>
          <label>
            New Project Name
            <input value={newProjectName} onChange={(e) => setNewProjectName(e.target.value)} />
          </label>
          <label>
            Working Root
            <input
              value={workspaceRoot}
              onChange={(e) => setWorkspaceRoot(e.target.value)}
              placeholder="Absolute path"
            />
          </label>
          <label>
            Root Prompt
            <input value={rootPrompt} onChange={(e) => setRootPrompt(e.target.value)} />
          </label>
          <label>
            Root Context (JSON/text)
            <input value={rootContextInput} onChange={(e) => setRootContextInput(e.target.value)} />
          </label>
        </div>
        <div className="rack-actions">
          <button onClick={handleCreateProject}>Create</button>
          <button onClick={handleCreateNode} disabled={!selectedProjectId || isCreatingNode}>
            {isCreatingNode ? "Creating..." : "Create Node"}
          </button>
          <button
            onClick={() => void handlePlanGates()}
            disabled={!selectedProjectId || !selectedNode || planningNodeId !== null}
          >
            {planningNodeId ? "Planning..." : "Plan Gates"}
          </button>
          <button
            onClick={() => void handleRunFirstGate()}
            disabled={!selectedProjectId || !selectedNode || isRunningGate}
          >
            {isRunningGate ? "Running Gate..." : "Run First Gate"}
          </button>
          <button
            onClick={handleRollback}
            disabled={!snapshot?.tree_state.current_gate_id || isRollingBack}
          >
            {isRollingBack ? "Rolling Back..." : "Rollback Current Gate"}
          </button>
          <button onClick={handleResetProject} disabled={!selectedProjectId || isResettingProject}>
            {isResettingProject ? "Resetting..." : "Reset Project"}
          </button>
        </div>
        {isRunningGate ? <p data-testid="action-loading-run-gate">Running gate request...</p> : null}
        {selectedNodeNeedsReplan ? (
          <p className="hint-warning">Selected node is `needs_replan`; run Plan Gates first.</p>
        ) : null}
      </section>

      <main className="workspace-shell">
        <section className="tree-panel">
          <div className="tree-panel-header">
            <h2>Conversation Tree</h2>
            <div className="branch-chips">
              {branchChips.map((chip) => (
                <span key={chip} className="chip">
                  {chip}
                </span>
              ))}
            </div>
            <span className="nodes-pill">{nodes.length} nodes</span>
          </div>
          <WorkflowGraph
            nodes={nodes}
            currentNodeId={currentNodeId}
            selectedNodeId={effectiveSelectedNodeId}
            onNodeClick={(nodeId) => setSelectedNodeId(nodeId)}
          />
        </section>

        <aside className="lens-panel">
          <ContextLens snapshot={snapshot} />
          <NodeDetailPanel
            selectedNode={selectedNode}
            currentNodeId={currentNodeId}
            statusAlias={selectedStatusAlias}
            splitWarnings={splitWarnings}
            splitLoadingMode={splitLoadingMode}
            isSavingPrompt={isSavingPrompt}
            planningNodeId={planningNodeId}
            onSplitNode={async (mode, promptOverride) => {
              await handleSplit(mode, promptOverride);
            }}
            onPlanGates={async () => {
              await handlePlanGates();
            }}
            onSavePrompt={handleSaveNodePrompt}
            onRetrySplit={handleRetrySplit}
          />
          <ReconfirmationPanel
            reconfirmations={reconfirmations}
            onSelectNode={(nodeId) => setSelectedNodeId(nodeId)}
            onReplanNode={async (nodeId) => {
              await handlePlanGates(nodeId);
            }}
            planningNodeId={planningNodeId}
          />
        </aside>
      </main>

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
