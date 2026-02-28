import React from "react";

import type { Snapshot } from "../../contracts";

type Props = {
  snapshot: Snapshot | null;
};

export function ContextLens({ snapshot }: Props) {
  if (!snapshot) {
    return (
      <section className="panel context-lens">
        <div className="context-lens-head">
          <h3>Context Lens</h3>
        </div>
        <p>No snapshot loaded.</p>
      </section>
    );
  }

  const openQuestions = Array.isArray(snapshot.persistent_layer.open_questions)
    ? snapshot.persistent_layer.open_questions
    : [];
  const assumptions = Array.isArray(snapshot.working_layer.active_assumptions)
    ? snapshot.working_layer.active_assumptions
    : [];
  const pendingItems = Array.isArray(snapshot.working_layer.pending_plan_reconfirmations)
    ? snapshot.working_layer.pending_plan_reconfirmations
    : [];
  const deferredItems = Array.isArray(snapshot.working_layer.deferred_replan_nodes)
    ? snapshot.working_layer.deferred_replan_nodes
    : [];
  const nodeRegistry = Array.isArray(snapshot.tree_state.node_registry)
    ? snapshot.tree_state.node_registry
    : [];

  const unresolved = openQuestions.filter(
    (q) => (q.status ?? "open") === "open"
  ).length;
  const pendingReconfirmations = pendingItems.filter(
    (item) => (item.status ?? "pending") === "pending"
  ).length;
  const deferredReplans = deferredItems.length;

  return (
    <section className="panel context-lens">
      <div className="context-lens-head">
        <h3>Context Lens</h3>
      </div>
      <div className="lens-block">
        <p className="lens-title">Status</p>
        <p>Snapshot: {snapshot.snapshot_version}</p>
        <p>Last audit: {snapshot.last_audit_seq}</p>
        <p>Current node: {snapshot.tree_state.current_node_id ?? "-"}</p>
        <p>Current gate: {snapshot.tree_state.current_gate_id ?? "-"}</p>
      </div>
      <div className="lens-block">
        <p className="lens-title">Context</p>
        <p>Unresolved questions: {unresolved}</p>
        <p>Active assumptions: {assumptions.length}</p>
        <p>Pending reconfirmations: {pendingReconfirmations}</p>
        <p>Deferred replans: {deferredReplans}</p>
        <p>Total nodes: {nodeRegistry.length}</p>
      </div>
    </section>
  );
}
