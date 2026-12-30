export type Lang = 'zh' | 'en'
export type T = (zh: string, en: string) => string
export type Status = 'unchanged' | 'changed' | 'added' | 'removed' | 'error'
export type Side = 'base' | 'target'
export type Field = 'input' | 'output'
export type View = 'merged' | Side
export type Tab = Field | 'topology' | 'error'
export type Json = string | number | boolean | null | Json[] | { [key: string]: Json }
export interface Meta {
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
  demo: boolean
  runs: Meta[]
  base: string | null
  target: string | null
  issues: { code: string; file?: string; id?: string }[]
}
export interface RawNode {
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
  total_base_ms: number
  total_target_ms: number
  output_drifts: number
  input_drifts: number
  latency_regressions: number
  edges_added: number
  edges_removed: number
}
export interface Report {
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
  signal: 'stable' | 'insufficient' | 'watch' | 'regression' | 'added' | 'removed'
}
export interface Trend {
  overall: Metric
  nodes: Metric[]
  min_samples: number
  case_id: string
  base_version: string
  target_version: string
}
export type Preview = { base: string; target: string }
