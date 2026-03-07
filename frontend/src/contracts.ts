export type ProjectSummary = {
  project_id: string;
  name: string;
  folder_name?: string;
  workspace_root: string;
  snapshot_version: number;
  last_audit_seq: number;
  current_node_id: string | null;
  current_gate_id: string | null;
};

export type NodeStatus =
  | "locked"
  | "draft"
  | "planned"
  | "running"
  | "blocked"
  | "needs_replan"
  | "closed";

export type GatePlan = {
  gate_id: string;
  title: string;
  status: string;
};

export type GoalParse = {
  what?: string;
  why?: string;
  simulation_patch_type?: "clarification" | "breaking" | "scope_shift";
  simulation_impacted_node_ids?: string[];
  simulation_latency_ms?: number;
};

export type NodeRecord = {
  id: string;
  type: string;
  status: NodeStatus | string;
  parent_id: string | null;
  children_ids: string[];
  transition_type: "DEEPEN" | "NEW_SCOPE";
  planning_mode: "walking_skeleton" | "slice" | "finish" | null;
  depth: number;
  prompt?: string;
  goal_parse?: GoalParse;
  gate_plan?: GatePlan[];
  references?: string[];
  is_superseded?: boolean;
  superseded_by?: number | null;
  split_revision?: number;
  split_metadata?: Record<string, unknown> | null;
  hierarchical_number?: string;
  short_title?: string;
};

export type VersionRecord = {
  version_id: string;
  parent_version_id: string | null;
  snapshot_version: number;
  trigger: string;
  trigger_node_id?: string | null;
  label: string;
  created_at: string;
  is_active: boolean;
};

export type VersionIndex = {
  active_version_id: string | null;
  versions: VersionRecord[];
};

export type SplitWarning = {
  code: string;
  message: string;
  recoverable: boolean;
  action_hint: string;
};

export type PendingPlanReconfirmation = {
  reconfirmation_id?: string;
  parent_node_id?: string;
  source_node_id?: string;
  source_gate_id?: string;
  source_snapshot_version?: number;
  patch_type?: string;
  impacted_node_ids?: string[];
  status?: "pending" | "resolved";
  resolution?: string | null;
  created_at?: string;
  resolved_at?: string | null;
};

export type DeferredReplanNode = {
  node_id?: string;
  source_node_id?: string;
  source_gate_id?: string;
  source_snapshot_version?: number;
  reason?: string;
  created_at?: string;
};

export type Snapshot = {
  schema_version: string;
  snapshot_version: number;
  last_audit_seq: number;
  project: {
    id: string;
    name: string;
    workspace_root: string;
    why: string;
  };
  persistent_layer: {
    original_intent: string;
    root_prompt?: string;
    root_context?: Record<string, unknown>;
    open_questions: Array<{ id?: string; status?: string }>;
  };
  working_layer: {
    active_assumptions: Array<{ id?: string }>;
    pending_plan_reconfirmations?: PendingPlanReconfirmation[];
    deferred_replan_nodes?: DeferredReplanNode[];
  };
  tree_state: {
    current_node_id: string | null;
    current_gate_id: string | null;
    node_registry: NodeRecord[];
  };
};

export type AuditEvent = {
  seq: number;
  event_id: string;
  type: string;
  payload: Record<string, unknown>;
  node_id?: string;
  gate_id?: string;
};
