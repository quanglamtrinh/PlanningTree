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
        <h3>Node Detail</h3>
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
      <h3>Node Detail</h3>
      <p>Node ID: {selectedNode.id}</p>
      <p>Status: {selectedNode.status}</p>
      <p>Status alias: {statusAlias}</p>
      <p>Type: {selectedNode.type}</p>
      <p>Transition: {selectedNode.transition_type}</p>
      <p>Planning mode: {planningModeLabel}</p>
      <p>Current node: {currentNodeId ?? "-"}</p>
      <label style={{ display: "grid", gap: 6 }}>
        Prompt
        <textarea
          value={promptDraft}
          onChange={(event) => setPromptDraft(event.target.value)}
          rows={4}
          style={{ width: "100%", resize: "vertical" }}
        />
      </label>
      <div className="inline-actions">
        <button
          type="button"
          disabled={isSavingPrompt || isSuperseded || isPreviewMode}
          onClick={() => void onSavePrompt(promptDraft)}
        >
          {isSavingPrompt ? "Saving..." : "Save Prompt"}
        </button>
      </div>

      {canSplit ? (
        <div className="inline-actions">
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
          {canFinish ? (
            <button type="button" onClick={() => void onFinishTask()} disabled={isPlanning}>
              {isPlanning ? "Closing..." : "Finish Task"}
            </button>
          ) : (
            <span className="hint-warning">Finish is disabled while this node has active children.</span>
          )}
        </div>
      ) : null}

      {canPlanReplan ? (
        <div className="inline-actions">
          <button type="button" onClick={() => void onPlanGates()} disabled={isPlanning}>
            {isPlanning ? "Planning..." : "Plan Gates"}
          </button>
        </div>
      ) : null}

      {splitWarnings.length > 0 ? (
        <div>
          <strong>Split warnings</strong>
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
        <strong>Gate plan</strong>
        {gatePlan.length === 0 ? (
          <p>No gates planned.</p>
        ) : (
          <ul className="simple-list">
            {gatePlan.map((gate) => (
              <li key={gate.gate_id}>
                {gate.gate_id} - {gate.title} ({gate.status})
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
