export type Lang = 'zh' | 'en'
export type T = (zh: string, en: string) => string
export type Status = 'unchanged' | 'changed' | 'added' | 'removed' | 'error' | 'unresolved'
export type Side = 'base' | 'target'
export type Field = 'input' | 'output'
export type View = 'merged' | Side
export type Tab = Field | 'topology' | 'error' | 'profile'
export interface WatchState {
  case_id: string
  revision: number
  busy: boolean
  exit_code: number | null
}
export type Scope = 'module' | 'class' | 'function'
export type Binding = [number, 'definition' | 'decorator', string]
export interface Profile {
  file: string
  line: number
  end_line: number
  code_hash: string
  calls: number
  self_ms: number
  mean_ms: number
  max_ms: number
  max_call?: number
  call_us?: number[]
  io_count: number
  intervals: [number, number][]
  line_metrics: [number, number, number][]
  hit_lines?: number[]
  unobservable_lines?: number[]
  callers: Record<string, number>
  scope?: Scope
}
export interface SourceSymbol {
  id: string
  file: string
  name: string
  line: number
  end_line: number
  hash: string
  lines: [number, string, string?][]
  scope?: Scope
  bindings?: Binding[]
}
export interface CodeEdit {
  node_id: string
  name: string
  file: string
  kind: 'added' | 'removed' | 'edited'
  executed_before: boolean
  executed_after: boolean
  hit_before: number[] | null
  hit_after: number[] | null
  before_lines: number[]
  after_lines: number[]
  before_text: string[]
  after_text: string[]
  alignment_limited?: boolean
  bindings_before?: Binding[]
  bindings_after?: Binding[]
  unknown_before?: number[]
  unknown_after?: number[]
}
export type Json = string | number | boolean | null | Json[] | { [key: string]: Json }
export type Measurement = {
  collector:
    'settrace' | 'sdk' | 'settrace+monitoring' | 'exec' | 'exec-text' | 'exec-json' | 'exec-steps'
  lines: boolean
  io: boolean
  max_chars?: number
  io_limit?: number
  python?: string
  platform?: string
  implementation?: string
  machine?: string
}
export interface TimingCheck {
  status: 'matched' | 'incomparable' | 'unverified'
  differences: string[]
}
export interface Meta {
  origin?: string
  measurement?: Measurement
  version: string
  run_id: string
  case_id: string
  started_at: string
  duration_ms: number
  node_count: number
  status: 'ok' | 'error'
  label?: string
}
export interface Listing {
  watch?: WatchState | null
  demo: boolean
  runs: Meta[]
  base: string | null
  target: string | null
  issues: { code: string; file?: string; id?: string }[]
}
export interface RawNode {
  process?: { exit_code: number; stdout: 'text' | 'json' | null }
  profile?: Profile
  source_format?: 'logical-v1'
  source_index?: SourceSymbol[]
  node_id: string
  name: string
  parent_id: string | null
  depends_on?: string[]
  input: Json
  output: Json
  start_us: number
  latency_ms: number
  status: 'ok' | 'error'
  tags?: Record<string, Json>
  error: null | { type: string; message: string; stack: string }
  capture_warnings?: string[]
  capture_gaps?: { input?: string[]; output?: string[] }
}
export interface Op {
  op: 'add' | 'remove' | 'replace'
  path: string
  before?: Json
  after?: Json
  lines?: {
    op: 'equal' | 'replace' | 'insert' | 'delete'
    base: [number, number]
    target: [number, number]
  }[]
}
export interface Timing {
  delta_ms: number | null
  delta_pct: number | null
  trend: string
  regressed: boolean
}
export interface Item {
  alignment?: {
    method: 'input' | 'parent' | 'parent_input' | 'position'
    base_node_id: string
    target_node_id: string
  }
  node_id: string
  name: string
  status: Status
  reasons: string[]
  exact_match: boolean
  base: RawNode | null
  target: RawNode | null
  latency: Timing
  io_diff: {
    comparable: boolean
    output_comparable: boolean
    input_incomplete: boolean
    output_incomplete: boolean
    sample_prefix?: number
    input_changed: boolean
    output_changed: boolean
    input_ops: Op[]
    output_ops: Op[]
    ignored: string[]
    input_truncated: boolean
    output_truncated: boolean
  }
  topology: { parents_before: string[]; parents_after: string[] }
}
export interface EdgeData {
  scored?: boolean
  source: string
  target: string
  status: 'added' | 'removed' | 'unchanged'
  layout: boolean
}
export interface Config {
  threshold_pct: number
  min_delta_ms: number
  ignore: string[]
}
export interface Summary extends Timing, Record<Status, number> {
  ambiguous: number
  unscored_edges: number
  code_changes: number
  total_base_ms: number
  total_target_ms: number
  output_drifts: number
  input_drifts: number
  latency_regressions: number
  edges_added: number
  edges_removed: number
}
export interface Report {
  timing_check: TimingCheck
  code_changes: CodeEdit[]
  diagnostics: {
    errors: string[]
    same_input_drift: string[]
    upstream_drift: { node_id: string; parents: string[] }[]
    slowest_regression: string | null
  }
  summary: Summary
  config: Config
  base_run: Meta
  target_run: Meta
  warnings: string[]
  nodes: Item[]
  edges: EdgeData[]
}
export interface Stats {
  n: number
  p50: number | null
  p95: number | null
  errors: number
}
export interface Metric {
  node_id?: string
  name?: string
  base: Stats
  target: Stats
  p50: Timing
  p95: Timing
  signal: 'stable' | 'insufficient' | 'watch' | 'regression' | 'added' | 'removed' | 'incomparable'
}
export interface Trend {
  timing_check: TimingCheck
  warnings: string[]
  overall: Metric
  nodes: Metric[]
  min_samples: number
  case_id: string
  base_version: string
  target_version: string
}
export type Preview = { base: string; target: string }
