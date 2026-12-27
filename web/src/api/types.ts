export interface ContextInfo {
  name: string;
  provider?: string;
  target?: Record<string, unknown>;
  requirements?: string[];
}

export interface FlowRow {
  id: string;
  title?: unknown;
  description?: unknown;
  path?: string;
  runnable: boolean;
  suite?: string | null;
  tags?: string[];
  provider?: string | null;
  contexts?: ContextInfo[];
  default_context?: string | null;
  requirements?: string[];
  covers?: string[];
  calls?: string[];
  actions?: string[];
  danger?: string[];
}

export interface CollectionRow {
  kind: string;
  legacy_matrix?: boolean;
  id: string;
  key: string;
  title?: unknown;
  path?: string | null;
  tags?: string[];
  flows?: string[];
  flow_count?: number;
  axes?: string[];
}

export interface ActionInfo {
  name: string;
  description?: unknown;
  danger?: string;
  effects?: string[];
  args?: Record<string, unknown>;
  result?: Record<string, unknown>;
  providers?: string[];
  idempotent?: boolean;
}

export interface ActionsSnapshot {
  schema: string;
  registry_version: string;
  actions: ActionInfo[];
}

export interface GraphNode {
  id: string;
  kind: string;
  flow?: string;
  step_id?: string;
  description?: unknown;
  assert_message?: string;
  action?: string;
  args?: Record<string, unknown>;
  bind?: string;
  context?: string;
  danger?: string;
  effects?: string[];
}

export interface GraphEdge {
  from: string;
  to: string;
  kind?: string;
}

export interface GraphDocument {
  nodes: GraphNode[];
  edges: GraphEdge[];
  actions?: string[];
  called_flows?: string[];
  [key: string]: unknown;
}

export interface FlowDetail {
  schema: string;
  path: string;
  inventory: FlowRow;
  flow: Record<string, any>;
  graph: GraphDocument;
}

export interface ExecutionsSummary {
  schema: string;
  available: boolean;
  reason?: string | null;
  active: ExecutionJob | null;
  recent: ExecutionJob[];
}

export interface ExecutionItem {
  flow_id: string;
  status: string;
  exit_code?: number | null;
  started?: number | null;
  finished?: number | null;
  duration_s?: number | null;
  run_name?: string | null;
  error?: string | null;
  error_category?: string | null;
  progress?: Record<string, any> | null;
}

export interface ExecutionJob {
  id: string;
  status: string;
  created?: number;
  started?: number | null;
  finished?: number | null;
  duration_s?: number | null;
  flows?: string[];
  approvals?: string[];
  totals?: Record<string, number>;
  items?: ExecutionItem[];
  [key: string]: unknown;
}

export interface RunRow {
  name: string;
  status?: string | null;
  flow_id?: string | null;
  exit_code?: number | null;
  flow_hash?: string | null;
  modified?: number | null;
  [key: string]: unknown;
}

export interface HistoryEntry {
  name: string;
  kind: "run" | "suite" | "matrix" | string;
  path?: string;
  modified?: number | null;
  age_days?: number | null;
  bytes?: number | null;
  files?: number | null;
  flow_id?: string | null;
  status?: string | null;
}

export interface HistoryInfo {
  schema: string;
  root?: string | null;
  total: number;
  total_bytes: number;
  by_kind?: Record<string, { count: number; bytes: number }>;
  entries: HistoryEntry[];
}

export interface TestPlanRow {
  name: string;
  kind?: string | null;
  legacy_matrix?: boolean;
  plan_id?: string | null;
  title?: unknown;
  tags?: string[];
  entry_count?: number | null;
  totals?: Record<string, number>;
  exit_code?: number | null;
  modified?: number | null;
  shard?: { index: number; count: number } | null;
  flows?: string[];
  suite?: unknown;
}

export interface MatrixCell {
  id?: string;
  status?: string | null;
  error_category?: string | null;
  inputs?: Record<string, unknown>;
  duration_s?: number | null;
  attempts?: unknown[];
  error?: string | null;
  flaky?: boolean;
  artifacts?: string | null;
  [key: string]: unknown;
}

export interface SuiteEntry {
  id?: string;
  flow_id?: string;
  role?: string;
  status?: string | null;
  error_category?: string | null;
  modifier?: string | null;
  duration_s?: number | null;
  error?: string | null;
  reason?: string | null;
  soft_failures?: unknown[];
  artifacts?: string | null;
  [key: string]: unknown;
}

export interface PruneReport {
  candidate_count: number;
  candidate_bytes: number;
  candidates: HistoryEntry[];
  failures?: Array<{ name: string; error: string }>;
  deleted_count?: number;
  bytes_freed?: number;
  [key: string]: unknown;
}

export interface InstanceKind {
  provider: string;
  kind: string;
  title?: string;
  driver?: string;
  protocol?: string;
  modes?: string[];
  can_launch?: boolean;
  can_stop?: boolean;
  can_sweep?: boolean;
  default_key?: string;
  project_root?: string;
  uproject?: string;
  engine_root?: string;
  registry_dir?: string;
  default_idle_ttl_s?: number;
  [key: string]: unknown;
}

export interface InstanceOwnerMeta {
  origin?: string;
  pid?: number | string;
  job_id?: string;
  flow_id?: string;
  flow_index?: number;
  flow_total?: number;
  manual?: boolean;
  raw?: string;
}

export interface InstanceRecord {
  id: string;
  key: string;
  directory?: string;
  provider?: string;
  driver?: string;
  kind?: string;
  mode?: string;
  slot?: string;
  ownership?: string;
  state?: string | null;
  pid?: number;
  alive?: boolean | null;
  registered?: boolean;
  endpoint?: string;
  port?: number | null;
  protocol?: string;
  health_path?: string;
  invoke_path?: string;
  created_at?: number | null;
  last_used_at?: number | null;
  idle_ttl_s?: number | null;
  idle_deadline?: number | null;
  lease_active?: boolean;
  lease_owner?: string | null;
  lease_owner_meta?: InstanceOwnerMeta | null;
  lease_expires_at?: number | null;
  keep_reason?: string;
  keep_permanent?: boolean;
  fingerprint?: string | null;
  data?: Record<string, unknown>;
  adopt?: { key: string; spec: Record<string, unknown> };
  source?: string;
  can_stop?: boolean;
  can_launch?: boolean;
  [key: string]: unknown;
}

export interface InstanceDirectory {
  path: string;
  exists?: boolean;
  count?: number;
  error?: string;
}

export interface InstancesReport {
  schema: string;
  workspace?: string;
  directories: InstanceDirectory[];
  kinds: InstanceKind[];
  instances: InstanceRecord[];
  management: {
    available: boolean;
    providers: string[];
    errors: Array<{ provider: string; error: string }>;
  };
}

export interface InstanceActionResponse {
  schema: string;
  action: string;
  result?: Record<string, any> | null;
  snapshot: InstancesReport;
}
