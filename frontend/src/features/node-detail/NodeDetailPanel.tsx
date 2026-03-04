import React, { useEffect, useMemo, useState } from "react";

import type { NodeRecord, SplitWarning } from "../../contracts";

type Props = {
  selectedNode: NodeRecord | null;
  currentNodeId: string | null;
  statusAlias: string;
  hasActiveChildren: boolean;
  isPreviewMode: boolean;
  splitWarnings: SplitWarning[];
  splitLoadingMode: "walking_skeleton" | "slice" | null;
  isSavingPrompt: boolean;
  planningNodeId: string | null;
  onSplitNode: (mode: "walking_skeleton" | "slice", promptOverride?: string) => Promise<void>;
  onPlanGates: () => Promise<void>;
  onFinishTask: () => Promise<void>;
  onSavePrompt: (prompt: string) => Promise<void>;
  onRetrySplit: () => Promise<void>;
};

export function NodeDetailPanel({
  selectedNode,
  currentNodeId,
  statusAlias,
  hasActiveChildren,
  isPreviewMode,
  splitWarnings,
  splitLoadingMode,
  isSavingPrompt,
  planningNodeId,
  onSplitNode,
  onPlanGates,
  onFinishTask,
  onSavePrompt,
  onRetrySplit,
}: Props) {
  const [promptDraft, setPromptDraft] = useState("");

  useEffect(() => {
    const nextPrompt =
      selectedNode?.prompt ??
      (typeof selectedNode?.goal_parse?.what === "string" ? selectedNode.goal_parse.what : "");
    setPromptDraft(nextPrompt);
  }, [selectedNode?.id, selectedNode?.prompt, selectedNode?.goal_parse?.what]);

  const gatePlan = useMemo(
    () => (Array.isArray(selectedNode?.gate_plan) ? selectedNode?.gate_plan : []),
    [selectedNode?.gate_plan]
  );

  if (!selectedNode) {
    return (
      <section className="panel" data-testid="node-detail-panel">
        <div className="panel-header">
          <h3>Node Detail</h3>
        </div>
        <p>No node selected.</p>
      </section>
    );
  }

  const canRetrySplit = splitWarnings.some((item) => item.recoverable);
  const isPlanning = planningNodeId === selectedNode.id;
  const planningModeLabel = selectedNode.planning_mode ?? "unset";
  const isSuperseded = Boolean(selectedNode.is_superseded);
  const status = selectedNode.status;
  const canSplit = !isSuperseded && !isPreviewMode && (status === "draft" || status === "planned");
  const canFinish = canSplit && !hasActiveChildren;
  const canPlanReplan = !isSuperseded && !isPreviewMode && status === "needs_replan";

  return (
    <section className="panel" data-testid="node-detail-panel">
      <div className="panel-header">
        <h3>Node Detail</h3>
      </div>

      <div className="info-grid">
        <div className="info-row">
          <span className="info-label">ID</span>
          <span className="info-value is-id">{selectedNode.id}</span>
        </div>
        <div className="info-row">
          <span className="info-label">Status</span>
          <span className="info-value">{selectedNode.status}</span>
        </div>
        <div className="info-row">
          <span className="info-label">Alias</span>
          <span className="info-value">{statusAlias}</span>
        </div>
        <div className="info-row">
          <span className="info-label">Type</span>
          <span className="info-value">{selectedNode.type}</span>
        </div>
        <div className="info-row">
          <span className="info-label">Transition</span>
          <span className="info-value">{selectedNode.transition_type}</span>
        </div>
        <div className="info-row">
          <span className="info-label">Planning</span>
          <span className="info-value">{planningModeLabel}</span>
        </div>
        <div className="info-row">
          <span className="info-label">Current</span>
          <span className="info-value is-id">{currentNodeId ?? "—"}</span>
        </div>
      </div>

      <label className="label-field">
        Prompt
        <textarea
          value={promptDraft}
          onChange={(event) => setPromptDraft(event.target.value)}
          rows={4}
        />
      </label>
      <div className="inline-actions" style={{ marginTop: 6 }}>
        <button
          type="button"
          disabled={isSavingPrompt || isSuperseded || isPreviewMode}
          onClick={() => void onSavePrompt(promptDraft)}
        >
          {isSavingPrompt ? "Saving..." : "Save Prompt"}
        </button>
      </div>

      {canSplit ? (
        <>
          <div className="inline-actions" style={{ marginTop: 6 }}>
            <button
              type="button"
              onClick={() => void onSplitNode("walking_skeleton", promptDraft)}
              disabled={splitLoadingMode !== null}
            >
              {splitLoadingMode === "walking_skeleton" ? "Splitting WS..." : "Walking Skeleton"}
            </button>
            <button
              type="button"
              onClick={() => void onSplitNode("slice", promptDraft)}
              disabled={splitLoadingMode !== null}
            >
              {splitLoadingMode === "slice" ? "Splitting Slice..." : "Slice"}
            </button>
            <button type="button" onClick={() => void onFinishTask()} disabled={isPlanning || !canFinish}>
              {isPlanning ? "Closing..." : "Finish Task"}
            </button>
          </div>
          {!canFinish ? (
            <p className="hint-warning">Finish is disabled while this node has active children.</p>
          ) : null}
        </>
      ) : null}

      {canPlanReplan ? (
        <div className="inline-actions" style={{ marginTop: 6 }}>
          <button type="button" onClick={() => void onPlanGates()} disabled={isPlanning}>
            {isPlanning ? "Planning..." : "Plan Gates"}
          </button>
        </div>
      ) : null}

      {splitWarnings.length > 0 ? (
        <div>
          <p className="section-label">Split Warnings</p>
          <ul className="simple-list">
            {splitWarnings.map((warning, index) => (
              <li key={`${warning.code}-${index}`}>
                {warning.code}: {warning.message}
              </li>
            ))}
          </ul>
          {canRetrySplit ? (
            <button type="button" onClick={() => void onRetrySplit()}>
              Retry split
            </button>
          ) : null}
        </div>
      ) : null}

      <div>
        <p className="section-label">Gate Plan</p>
        {gatePlan.length === 0 ? (
          <p style={{ margin: 0, fontSize: 12, color: "#566172" }}>No gates planned.</p>
        ) : (
          <ul className="simple-list">
            {gatePlan.map((gate) => (
              <li key={gate.gate_id}>
                {gate.gate_id} — {gate.title} ({gate.status})
              </li>
            ))}
          </ul>
        )}
      </div>

      {selectedNode.status === "needs_replan" ? (
        <p className="hint-warning">Plan gates before running: this node is `needs_replan`.</p>
      ) : null}
      {selectedNode.status === "locked" ? (
        <p className="hint-warning">Node is locked and not actionable yet.</p>
      ) : null}
      {selectedNode.status === "closed" ? (
        <p className="hint-warning">Node is closed. Use Version History to restore older state.</p>
      ) : null}
      {selectedNode.is_superseded ? (
        <p className="hint-warning">This node is superseded and kept for history only.</p>
      ) : null}
    </section>
  );
}
