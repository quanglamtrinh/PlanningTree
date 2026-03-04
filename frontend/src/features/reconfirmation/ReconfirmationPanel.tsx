import React from "react";

import type { PendingPlanReconfirmation } from "../../contracts";

type Props = {
  reconfirmations: PendingPlanReconfirmation[];
  onSelectNode: (nodeId: string) => void;
  onReplanNode: (nodeId: string) => Promise<void>;
  planningNodeId: string | null;
};

export function ReconfirmationPanel({
  reconfirmations,
  onSelectNode,
  onReplanNode,
  planningNodeId
}: Props) {
  const items = Array.isArray(reconfirmations) ? reconfirmations : [];
  return (
    <section className="panel" data-testid="reconfirmation-panel">
      <div className="panel-header">
        <h3>Reconfirmation</h3>
      </div>
      {items.length === 0 ? <p>No pending or resolved reconfirmations.</p> : null}
      <div className="reconfirmation-list">
        {items.map((item) => {
          const impacted = Array.isArray(item.impacted_node_ids)
            ? item.impacted_node_ids.filter((nodeId): nodeId is string => typeof nodeId === "string")
            : [];
          const status = item.status ?? "pending";
          return (
            <article className="reconfirmation-item" key={item.reconfirmation_id ?? `${item.source_node_id}-${item.source_gate_id}`}>
              <p>
                <strong>{item.reconfirmation_id ?? "reconfirmation"}</strong> ({status})
              </p>
              <p>Patch: {item.patch_type ?? "-"}</p>
              <p>
                Source: {item.source_node_id ?? "-"} / {item.source_gate_id ?? "-"}
              </p>
              <p>Impacted nodes: {impacted.length === 0 ? "—" : impacted.join(", ")}</p>
              <div className="inline-actions">
                {impacted.map((nodeId) => {
                  const isPlanning = planningNodeId === nodeId;
                  return (
                    <React.Fragment key={`${item.reconfirmation_id}-${nodeId}`}>
                      <button type="button" onClick={() => onSelectNode(nodeId)}>
                        Select {nodeId}
                      </button>
                      <button
                        type="button"
                        data-testid={`replan-node-${nodeId}`}
                        onClick={() => void onReplanNode(nodeId)}
                        disabled={isPlanning}
                      >
                        {isPlanning ? "Replanning..." : `Replan ${nodeId}`}
                      </button>
                    </React.Fragment>
                  );
                })}
              </div>
            </article>
          );
        })}
      </div>
    </section>
  );
}
