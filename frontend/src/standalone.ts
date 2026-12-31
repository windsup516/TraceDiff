/**
 * The serverless edition only. No file bytes or diff results leave this process.
 * Python is the reference CLI/CI engine. Cross-runtime tests check the public wire format.
 */
import { sourceEdits, textChanges } from './sequence'
import { captureGaps, frameOnly, missingReturn } from './evidence'
import type { CodeEdit, SourceSymbol } from './types'
import type {
  Config,
  EdgeData,
  Item,
  Json,
  Measurement,
  Meta,
  Op,
  Preview,
  RawNode,
  Report,
  Stats,
  Timing,
  TimingCheck,
} from './types'

type Identity = { schema_version: 1; type: string; version: string; case_id: string; run_id: string }
type RecordNode = RawNode & Identity
type Run = { meta: Meta & Identity; nodes: RecordNode[] }
declare const __TRACEDIFF_SAMPLES__: Run[]
const runs = __TRACEDIFF_SAMPLES__.sort(
  (a, b) => Date.parse(b.meta.started_at) - Date.parse(a.meta.started_at),
)
const MAX_EDITS = 5000
const fail = (code: string): never => {
  throw new Error(code)
}
const allowedId = (v: unknown) =>
  typeof v === 'string' && v.trim().length > 0 && v.length <= 512 && !/[\u0000-\u001f\u007f]/.test(v)
const goodTime = (n: number) =>
  Number.isFinite(n) &&
  n >= 0 &&
  Number.isSafeInteger(Math.round(n * 1000)) &&
  Math.round(n * 1000) / 1000 === n
const pred = (n: RawNode | null) =>
  n ? [...(n.parent_id == null ? [] : [n.parent_id]), ...(n.depends_on || [])].sort(cmp) : []
const has = (s: unknown, key: string) => typeof s === 'object' && s !== null && Object.hasOwn(s, key)
const natural = (value: number) => Number.isSafeInteger(value) && value >= 0
const positive = (value: number) => natural(value) && value > 0

// JSON.parse accepts duplicate keys. Check object scopes before comparing so a
// repeated payload field cannot silently replace an earlier value.
function parseRow(line: string) {
  const obj = JSON.parse(line)
  const stack: Set<string>[] = []
  for (const match of line.matchAll(/"(?:[^"\\]|\\.)*"\s*:?|[{}]/g)) {
    const token = match[0]
    if (token === '{') stack.push(new Set())
    else if (token === '}') stack.pop()
    else if (token.endsWith(':')) {
      const key = JSON.parse(token.slice(0, -1))
      const scope = stack.at(-1)!
      if (scope.has(key)) fail('DUPLICATE_KEY')
      scope.add(key)
    }
  }
  return obj
}

function checkJson(x: unknown, d = 0) {
  if (d > 64) fail('NESTING_LIMIT')
  if (
    typeof x === 'number' &&
    (!Number.isFinite(x) || (Number.isInteger(x) && !Number.isSafeInteger(x)))
  )
    fail('UNSAFE_NUMBER: use the Python CLI or string IDs')
  if (x && typeof x === 'object') for (const v of Object.values(x)) checkJson(v, d + 1)
}

const profilers = ['settrace', 'settrace+monitoring']
const commands = ['exec', 'exec-text', 'exec-json', 'exec-steps']
const mode = ['collector', 'lines', 'io'] as const
const runtime = ['implementation', 'python', 'platform', 'machine'] as const
const stampSize = (s: Partial<Measurement>) =>
  Object.keys(s).filter((k) => k !== 'io_limit' && k !== 'max_chars').length

function validMeasurement(s: Measurement) {
  if (
    !s ||
    !['sdk', ...profilers, ...commands].includes(s.collector) ||
    (s.collector === 'exec' && s.io) ||
    (['exec-text', 'exec-json'].includes(s.collector) && !s.io) ||
    (s.lines && s.collector !== 'settrace') ||
    typeof s.lines !== 'boolean' ||
    typeof s.io !== 'boolean'
  )
    return false
  if (
    s.io_limit !== undefined &&
    (!s.io || !profilers.includes(s.collector) || !positive(s.io_limit) || s.io_limit > 128)
  )
    return false
  if (
    s.max_chars !== undefined &&
    (!s.io ||
      s.collector !== 'sdk' ||
      !positive(s.max_chars) ||
      s.max_chars < 64 ||
      s.max_chars > 1_000_000)
  )
    return false
  const count = stampSize(s)
  return (
    count === mode.length ||
    (count === mode.length + runtime.length &&
      runtime.every((k) => typeof s[k] === 'string' && /^[A-Za-z0-9_.-]{1,64}$/.test(s[k])))
  )
}

// Keep the legacy signals and warning order in sync with engine/measurement.py.
function checkTiming(runs: Run[]) {
  const stamps = runs.map(({ meta, nodes }): Partial<Measurement> => {
    if (meta.measurement) return meta.measurement
    if (!nodes.some((n) => n.profile)) return {}
    return {
      collector: nodes.some((n) => n.profile?.hit_lines) ? 'settrace+monitoring' : 'settrace',
      lines: nodes.some((n) => n.profile?.line_metrics.length),
      io: nodes.some((n) => n.profile?.io_count),
    }
  })
  const warnings: string[] = [],
    differences: string[] = []
  const sdk = stamps.filter((s) => s.collector === 'sdk' && s.io)
  const budgets = new Set(sdk.flatMap((s) => (s.max_chars === undefined ? [] : [s.max_chars])))
  for (const [fields, code] of [
    [mode, 'CAPTURE_MODE_MISMATCH'],
    [runtime, 'RUNTIME_MISMATCH'],
  ] as const) {
    const changed = fields.filter((k) => new Set(stamps.filter((s) => k in s).map((s) => s[k])).size > 1)
    const limitDiff =
      code === 'CAPTURE_MODE_MISMATCH' &&
      new Set(
        stamps
          .filter((s) => s.io && s.collector && profilers.includes(s.collector))
          .map((s) => s.io_limit ?? 8),
      ).size > 1
    const budgetDiff = code === 'CAPTURE_MODE_MISMATCH' && budgets.size > 1
    if (changed.length || limitDiff || budgetDiff) {
      differences.push(...changed)
      if (limitDiff) differences.push('io_limit')
      if (budgetDiff) differences.push('max_chars')
      warnings.push(code)
    }
  }
  if (
    (budgets.size && sdk.some((s) => s.max_chars === undefined)) ||
    new Set(stamps.map(stampSize)).size > 1
  )
    warnings.push('MEASUREMENT_MISSING')
  if (new Set(runs.map((r) => r.meta.case_id)).size > 1) {
    differences.push('case_id')
    warnings.push('CASE_MISMATCH')
  }
  const status: TimingCheck['status'] = warnings.length
    ? 'incomparable'
    : stamps[0].python && !commands.includes(stamps[0].collector!)
      ? 'matched'
      : 'unverified'
  return { timing_check: { status, differences }, warnings }
}

function validGap(value: Json, pointer: string) {
  if (typeof pointer !== 'string' || [...pointer].length > 1024) return false
  if (pointer === '') return true
  if (!pointer.startsWith('/') || /~(?![01])/.test(pointer)) return false
  for (const part of pointer.split('/').slice(1)) {
    const key = part.replaceAll('~1', '/').replaceAll('~0', '~')
    if (Array.isArray(value)) {
      if (!/^(0|[1-9][0-9]*)$/.test(key) || Number(key) >= value.length) return false
      value = value[Number(key)]
    } else if (value && typeof value === 'object' && Object.hasOwn(value, key)) value = value[key]
    else return false
  }
  return true
}

function validateGaps(n: RawNode) {
  const gaps = n.capture_gaps
  if (gaps === undefined) return
  if (!gaps || typeof gaps !== 'object' || Array.isArray(gaps)) return fail('INVALID_CAPTURE_GAPS')
  for (const [field, paths] of Object.entries(gaps)) {
    if (
      (field !== 'input' && field !== 'output') ||
      !Array.isArray(paths) ||
      !paths.length ||
      paths.length > 16384 ||
      new Set(paths).size !== paths.length ||
      !paths.every((p) => validGap(n[field], p))
    )
      fail('INVALID_CAPTURE_GAPS')
  }
}

const validScope = (scope: unknown) =>
  scope === undefined || scope === 'module' || scope === 'class' || scope === 'function'

function validBindings(s: SourceSymbol) {
  if (s.bindings === undefined) return true
  const available = new Set(s.lines.map((row) => row[0]))
  return (
    Array.isArray(s.bindings) &&
    s.bindings.every(
      (mark) =>
        Array.isArray(mark) &&
        mark.length === 3 &&
        available.delete(mark[0]) &&
        (mark[1] === 'definition' || mark[1] === 'decorator') &&
        allowedId(mark[2]),
    )
  )
}

function read(text: string): Run {
  const lines = text.split(/\r?\n/)
  if (lines.at(-1) === '') lines.pop()
  if (!lines.length) fail('INCOMPLETE_RUN')
  if (lines.length > 5001) fail('RUN_TOO_LARGE')
  const rows = lines.map((line, i) => {
    let obj
    try {
      obj = parseRow(line)
    } catch {
      fail('INVALID_JSONL · line ' + (i + 1))
    }
    if (!obj || typeof obj !== 'object' || Array.isArray(obj)) fail('INVALID_RECORD')
    checkJson(obj)
    return obj
  })
  const meta = rows.pop() as Run['meta']
  if (meta.type !== 'run_end') fail('INCOMPLETE_RUN')
  // Raw OTLP exports require the Python pair importer; never score provisional ordinals.
  if (meta.origin === 'otlp') fail('OTLP: use tracediff otel with the original exports')
  if (meta.measurement !== undefined && !validMeasurement(meta.measurement)) fail('INVALID_MEASUREMENT')
  if (meta.node_count !== rows.length) fail('NODE_COUNT_MISMATCH')
  if (
    !goodTime(meta.duration_ms) ||
    typeof meta.started_at !== 'string' ||
    !Number.isFinite(Date.parse(meta.started_at)) ||
    !/(Z|[+-]\d\d:\d\d)$/.test(meta.started_at)
  )
    fail('INVALID_RUN_END')
  for (const row of [...rows, meta]) {
    if (row.schema_version !== 1) fail('UNSUPPORTED_SCHEMA_VERSION')
    for (const k of ['run_id', 'version', 'case_id'] as const) {
      if (!allowedId(row[k]) || row[k] !== meta[k]) fail('INVALID_' + k.toUpperCase())
    }
    if (!['ok', 'error'].includes(row.status)) fail('INVALID_STATUS')
  }
  const ids = new Set<string>(),
    degree = new Map<string, number>(),
    children = new Map<string, string[]>()
  const symbols = new Set<string>()
  const collector = meta.measurement?.collector
  const command = !!collector && commands.includes(collector)
  let processSeen = false
  for (const n of rows as RecordNode[]) {
    if (n.type !== 'node' || !allowedId(n.node_id) || !allowedId(n.name)) fail('INVALID_NODE')
    if (ids.has(n.node_id)) fail('DUPLICATE_NODE_ID')
    if (n.parent_id !== null && !allowedId(n.parent_id)) fail('INVALID_PARENT')
    if (n.depends_on !== undefined && (!Array.isArray(n.depends_on) || !n.depends_on.every(allowedId)))
      fail('INVALID_PARENT')
    if (
      n.capture_warnings !== undefined &&
      (!Array.isArray(n.capture_warnings) || !n.capture_warnings.every(allowedId))
    )
      fail('INVALID_CAPTURE_WARNINGS')
    if (!goodTime(n.latency_ms) || !Number.isSafeInteger(n.start_us) || n.start_us < 0)
      fail('INVALID_LATENCY')
    if (!has(n, 'input') || !has(n, 'output')) fail('MISSING_FIELD')
    if (n.tags !== undefined && (!n.tags || typeof n.tags !== 'object' || Array.isArray(n.tags)))
      fail('INVALID_TAGS')
    validateGaps(n)
    if (n.process !== undefined) {
      const p = n.process
      const stdout = collector === 'exec-json' ? 'json' : collector === 'exec-text' ? 'text' : null
      if (
        !command ||
        !p ||
        Object.keys(p).length !== 2 ||
        !Number.isInteger(p.exit_code) ||
        p.exit_code < -(2 ** 31) ||
        p.exit_code >= 2 ** 32 ||
        (p.exit_code === 0) !== (n.status === 'ok') ||
        n.status !== meta.status ||
        p.stdout !== stdout ||
        n.node_id !== 'process' ||
        n.start_us !== 0 ||
        n.latency_ms !== meta.duration_ms ||
        n.parent_id !== null ||
        n.depends_on?.length ||
        n.input !== null ||
        (!stdout && n.output !== null)
      )
        fail('INVALID_PROCESS')
      processSeen = true
    }
    const p = n.profile
    if (
      p !== undefined &&
      (!p ||
        !allowedId(p.file) ||
        !validScope(p.scope) ||
        !allowedId(p.code_hash) ||
        ![p.calls, p.line, p.end_line].every(positive) ||
        p.end_line < p.line ||
        !natural(p.io_count) ||
        (p.hit_lines !== undefined &&
          (!Array.isArray(p.hit_lines) ||
            !p.hit_lines.every((x, i, arr) => positive(x) && (!i || arr[i - 1] < x)) ||
            p.line_metrics?.length)) ||
        (p.max_call !== undefined && (!positive(p.max_call) || p.max_call > p.calls)) ||
        (p.call_us !== undefined &&
          (!Array.isArray(p.call_us) ||
            p.call_us.length > Math.min(p.calls, 128) ||
            !p.call_us.every(natural))) ||
        p.io_count > p.calls ||
        !p.callers ||
        typeof p.callers !== 'object' ||
        Array.isArray(p.callers) ||
        !Object.entries(p.callers).every(([k, v]) => allowedId(k) && positive(v)) ||
        ![p.self_ms, p.mean_ms, p.max_ms].every(goodTime) ||
        !Array.isArray(p.intervals) ||
        p.intervals.length > 128 ||
        !Array.isArray(p.line_metrics) ||
        !p.line_metrics.every(
          (x) => Array.isArray(x) && x.length === 3 && positive(x[0]) && positive(x[1]) && natural(x[2]),
        ) ||
        new Set(p.line_metrics.map((row) => row[0])).size !== p.line_metrics.length ||
        !p.intervals.every((x) => Array.isArray(x) && x.length === 2 && x.every(natural)))
    )
      fail('INVALID_PROFILE')
    if (p?.unobservable_lines !== undefined) {
      const observed = new Set(p.hit_lines ?? p.line_metrics.map((x) => x[0]))
      if (
        !Array.isArray(p.unobservable_lines) ||
        !p.unobservable_lines.every(
          (x, i, arr) =>
            positive(x) && x >= p.line && x <= p.end_line && (!i || arr[i - 1] < x) && !observed.has(x),
        )
      )
        fail('INVALID_PROFILE')
    }
    if (n.source_format !== undefined && (n.source_format !== 'logical-v1' || !n.source_index))
      fail('INVALID_SOURCE')
    if (
      n.source_index !== undefined &&
      (!Array.isArray(n.source_index) ||
        !n.source_index.every(
          (s) =>
            s &&
            allowedId(s.id) &&
            allowedId(s.name) &&
            allowedId(s.file) &&
            allowedId(s.hash) &&
            validScope(s.scope) &&
            positive(s.line) &&
            positive(s.end_line) &&
            s.end_line >= s.line &&
            Array.isArray(s.lines) &&
            s.lines.every(
              (x) =>
                Array.isArray(x) &&
                (x.length === 2 || x.length === 3) &&
                positive(x[0]) &&
                x[0] >= s.line &&
                x[0] <= s.end_line &&
                allowedId(x[1]) &&
                (x[2] === undefined || typeof x[2] === 'string'),
            ) &&
            validBindings(s),
        ))
    )
      fail('INVALID_SOURCE')
    for (const s of n.source_index || []) {
      if (symbols.has(s.id)) fail('INVALID_SOURCE')
      symbols.add(s.id)
    }
    if (
      n.status === 'error'
        ? !n.error ||
          n.output !== null ||
          [n.error.type, n.error.message, n.error.stack].some((x) => typeof x !== 'string')
        : n.error !== null
    )
      fail('INVALID_ERROR')
    const parents = pred(n)
    if (new Set(parents).size !== parents.length) fail('DUPLICATE_PARENT')
    if (parents.includes(n.node_id)) fail('SELF_REFERENCE')
    ids.add(n.node_id)
    degree.set(n.node_id, parents.length)
    for (const p of parents) {
      if (!children.has(p)) children.set(p, [])
      children.get(p)!.push(n.node_id)
    }
  }
  if (
    command &&
    (!processSeen ||
      (collector !== 'exec-steps' && rows.length !== 1) ||
      (collector === 'exec-steps' && rows.length === 1 && meta.status === 'ok') ||
      rows.some(
        (n) =>
          n.node_id !== 'process' &&
          (n.parent_id === null ||
            n.start_us + Math.round(n.latency_ms * 1000) > Math.round(meta.duration_ms * 1000)),
      ))
  )
    fail('INVALID_PROCESS')
  if ([...children.keys()].some((k) => !ids.has(k))) fail('MISSING_PARENT')
  const roots = [...ids].filter((k) => !degree.get(k))
  for (const k of roots) {
    for (const c of children.get(k) || []) {
      degree.set(c, degree.get(c)! - 1)
      if (!degree.get(c)) roots.push(c)
    }
  }
  if (roots.length !== ids.size) fail('CYCLE')
  return { meta, nodes: rows }
}

function timing(a: number | undefined, b: number | undefined, cfg: Config, comparable: boolean) {
  const bounds = { threshold_pct: cfg.threshold_pct, min_delta_ms: cfg.min_delta_ms }
  if (a == null || b == null)
    return { ...bounds, regressed: false, delta_ms: null, delta_pct: null, trend: 'unpaired' }
  const before = Math.round(a * 1000),
    delta = Math.round(b * 1000) - before
  const pct = before ? (delta * 100) / before : delta === 0 ? 0 : null
  if (!comparable)
    return { ...bounds, regressed: false, delta_ms: delta / 1000, delta_pct: pct, trend: 'incomparable' }
  const regressed =
    delta > Math.round(cfg.min_delta_ms * 1000) && (pct === null || pct > cfg.threshold_pct)
  const trend = !delta
    ? 'equal'
    : delta < 0
      ? 'faster'
      : !before
        ? 'from_zero'
        : regressed
          ? 'slower'
          : 'within_threshold'
  return { ...bounds, regressed, delta_ms: delta / 1000, delta_pct: pct, trend }
}

function io(a: RecordNode | null, b: RecordNode | null, cfg: Config): Item['io_diff'] {
  const paired = !!(
    a &&
    b &&
    ![a, b].some((r) => frameOnly(r) || r.capture_warnings?.includes('METADATA_ONLY'))
  )
  const process = !!(a?.process || b?.process)
  const missing =
    paired && (missingReturn(a) || missingReturn(b) || a?.process?.stdout !== b?.process?.stdout)
  const hidden = new Set<string>()
  const filters = cfg.ignore.map((p) => p.split('/'))
  const result: Item['io_diff'] = {
    input_changed: false,
    output_changed: false,
    input_ops: [],
    output_ops: [],
    ignored: [],
    input_truncated: false,
    output_truncated: false,
    comparable: paired && !process,
    output_comparable:
      paired &&
      (!process || !!a?.process?.stdout) &&
      !missing &&
      a?.status === 'ok' &&
      b?.status === 'ok',
    input_incomplete: false,
    output_incomplete: missing,
  }
  if (!paired || !a || !b) return result
  const budgets = [a, b]
    .filter((n) => n.capture_warnings?.includes('SAMPLED_IO'))
    .map((n) => n.profile?.io_count || 0)
  if (budgets.length && Math.min(...budgets) > 0) result.sample_prefix = Math.min(...budgets)
  for (const field of ['input', 'output'] as const) {
    if (field === 'input' ? !result.comparable : !result.output_comparable) continue
    const multi = (a.profile?.io_count || 0) > 1 || (b.profile?.io_count || 0) > 1
    const gaps = new Set([a, b].flatMap((n) => captureGaps(n, field, multi, result.sample_prefix)))
    if (gaps.size) {
      if (field === 'input') {
        result.comparable = false
        result.input_incomplete = true
      } else {
        result.output_comparable = false
        result.output_incomplete = true
      }
    }
    const ops: Op[] = []
    let truncated = false
    function walk(x: Json | undefined, y: Json | undefined, path: string) {
      if (x === y || truncated || gaps.has(path)) return
      if (
        x !== null &&
        y !== null &&
        typeof x === 'object' &&
        typeof y === 'object' &&
        Array.isArray(x) === Array.isArray(y)
      ) {
        const keys = [...new Set([...Object.keys(x), ...Object.keys(y)])]
        if (!Array.isArray(x)) keys.sort(cmp)
        const get = (v: object, k: string) =>
          Object.hasOwn(v, k) ? (v as Record<string, Json>)[k] : undefined
        for (const k of keys) {
          walk(get(x, k), get(y, k), path + '/' + k.replaceAll('~', '~0').replaceAll('/', '~1'))
          if (truncated) break
        }
        return
      }
      const full = '/' + field + path,
        parts = full.split('/')
      if (
        filters.some((f) => f.length <= parts.length && f.every((p, i) => p === '*' || p === parts[i]))
      ) {
        if (hidden.size < MAX_EDITS) hidden.add(full)
        return
      }
      if (ops.length >= MAX_EDITS) {
        truncated = true
        return
      }
      const op: Op = { path, op: x === undefined ? 'add' : y === undefined ? 'remove' : 'replace' }
      if (x !== undefined) op.before = x
      if (y !== undefined) op.after = y
      if (typeof x === 'string' && typeof y === 'string') op.lines = textChanges(x, y)
      ops.push(op)
    }
    const values = (n: RecordNode) => (multi && n.profile?.io_count === 1 ? [n[field]] : n[field])
    const x = values(a),
      y = values(b)
    if (multi && result.sample_prefix && Array.isArray(x) && Array.isArray(y))
      walk(x.slice(0, result.sample_prefix), y.slice(0, result.sample_prefix), '')
    else walk(x, y, '')
    ops.sort((x, y) => cmp(x.path, y.path))
    if (field === 'input') {
      result.input_ops = ops
      result.input_changed = !!ops.length
      result.input_truncated = truncated
    } else {
      result.output_ops = ops
      result.output_changed = !!ops.length
      result.output_truncated = truncated
    }
  }
  result.ignored = [...hidden].sort(cmp)
  return result
}

function cmp(a: string, b: string) {
  // Python orders Unicode code points, not UTF-16 code units. Among
  // valid strings equal code points also have identical UTF-16 lengths.
  for (let i = 0; i < a.length && i < b.length; i++) {
    const delta = a.codePointAt(i)! - b.codePointAt(i)!
    if (delta) return delta
  }
  return a.length - b.length
}
function graph(nodes: Item[]) {
  const children = new Map<string, Set<string>>(),
    edges: EdgeData[] = []
  function add(source: string, target: string) {
    if (!children.has(source)) children.set(source, new Set())
    children.get(source)!.add(target)
  }
  for (const n of nodes) {
    const a = new Set(n.topology.parents_before),
      b = new Set(n.topology.parents_after)
    for (const p of new Set([...a, ...b])) {
      if (b.has(p)) add(p, n.node_id)
      edges.push({
        source: p,
        target: n.node_id,
        status: !a.has(p) ? 'added' : !b.has(p) ? 'removed' : 'unchanged',
        layout: true,
      })
    }
  }
  edges.sort((a, b) => cmp(a.source, b.source) || cmp(a.target, b.target))
  for (const e of edges) {
    if (e.status !== 'removed') continue
    const queue = new Set([e.target])
    for (const id of queue) {
      if (id === e.source) {
        e.layout = false
        break
      }
      for (const child of children.get(id) || []) queue.add(child)
    }
    if (e.layout) add(e.source, e.target)
  }
  return edges
}

function compare(base: Run, target: Run, config: Config) {
  const { timing_check, warnings } = checkTiming([base, target])
  const comparable = timing_check.status !== 'incomparable'
  const index = (r: Run) => new Map(r.nodes.map((n) => [n.node_id, n]))
  const left = index(base),
    right = index(target)
  const formats = new Set(
    [...base.nodes, ...target.nodes].flatMap((n) =>
      (n.source_index ?? []).map((s) => (s.scope !== undefined) + ':' + (n.source_format ?? '')),
    ),
  )
  const mixed = formats.size > 1
  const keys = [...new Set([...left.keys(), ...right.keys()])].sort(cmp)
  const nodes = keys.map((node_id): Item => {
    const a = left.get(node_id) || null,
      b = right.get(node_id) || null
    const parents_before = pred(a),
      parents_after = pred(b)
    const latency = timing(a?.latency_ms, b?.latency_ms, config, comparable)
    const io_diff = io(a, b, config),
      reasons: string[] = []
    if (!a) reasons.push('node_added')
    if (!b) reasons.push('node_removed')
    if (b?.status === 'error') reasons.push('execution_error')
    if (a && b) {
      if (a.status === 'error' && b.status === 'ok') reasons.push('recovered')
      if (a.name !== b.name) reasons.push('renamed')
      if (a.profile && b.profile) {
        if (
          !mixed &&
          (a.profile.scope !== undefined) === (b.profile.scope !== undefined) &&
          a.profile.code_hash !== b.profile.code_hash
        )
          reasons.push('code_changed')
        if (a.profile.calls !== b.profile.calls) reasons.push('calls_changed')
      }
      if (JSON.stringify(parents_before) !== JSON.stringify(parents_after))
        reasons.push('parents_changed')
      if (io_diff.input_changed) reasons.push('input_changed')
      if (io_diff.output_changed) reasons.push('output_changed')
      if (latency.regressed) reasons.push('latency_regressed')
    }
    const incomplete = io_diff.input_incomplete || io_diff.output_incomplete
    const status = !b
      ? 'removed'
      : b.status === 'error'
        ? 'error'
        : !a
          ? 'added'
          : reasons.length
            ? 'changed'
            : incomplete
              ? 'unresolved'
              : 'unchanged'
    const exact_match =
      !mixed &&
      !a?.process &&
      !b?.process &&
      !incomplete &&
      !reasons.length &&
      !io_diff.ignored.length &&
      !a?.capture_warnings?.length &&
      !b?.capture_warnings?.length &&
      latency.trend === 'equal'
    return {
      node_id,
      name: (b || a)!.name,
      status,
      reasons,
      base: a,
      target: b,
      latency,
      exact_match,
      io_diff,
      topology: { parents_before, parents_after },
    }
  })
  const edges = graph(nodes),
    a = base.meta,
    b = target.meta
  const symbols = (run: Run) =>
    new Map(run.nodes.flatMap((n) => (n.source_index || []).map((s) => [s.id, s] as const)))
  const old = symbols(base),
    fresh = symbols(target)
  const code_changes: CodeEdit[] = []
  function hit(row: RecordNode | undefined, lines: number[]) {
    if (!row) return []
    if (row.profile?.hit_lines) {
      const seen = new Set(row.profile.hit_lines)
      return lines.filter((line) => seen.has(line))
    }
    const events = row.profile?.line_metrics
    if (!events?.length) return null
    const seen = new Set(events.filter((x) => x[1]).map((x) => x[0]))
    return lines.filter((line) => seen.has(line))
  }
  if (mixed) warnings.push('SOURCE_INDEX_MISMATCH')
  if (!mixed && old.size && fresh.size)
    for (const key of [...new Set([...old.keys(), ...fresh.keys()])].sort(cmp)) {
      const prev = old.get(key),
        now = fresh.get(key),
        rec = (now || prev)!
      if (prev?.hash === now?.hash) continue
      const l = prev?.lines || [],
        r = now?.lines || []
      const { before, after, limited } = sourceEdits(l, r)
      const beforeNos = new Set(before.map((x) => x[0])),
        afterNos = new Set(after.map((x) => x[0]))
      const bindings_before = prev?.bindings?.filter((x) => beforeNos.has(x[0]))
      const bindings_after = now?.bindings?.filter((x) => afterNos.has(x[0]))
      const unknown_before = left.get(key)?.profile?.unobservable_lines?.filter((n) => beforeNos.has(n))
      const unknown_after = right.get(key)?.profile?.unobservable_lines?.filter((n) => afterNos.has(n))
      code_changes.push({
        node_id: key,
        ...(bindings_before?.length ? { bindings_before } : {}),
        ...(bindings_after?.length ? { bindings_after } : {}),
        ...(unknown_before?.length ? { unknown_before } : {}),
        ...(unknown_after?.length ? { unknown_after } : {}),
        name: rec.name,
        file: rec.file,
        kind: !prev ? 'added' : !now ? 'removed' : 'edited',
        ...(limited ? { alignment_limited: true } : {}),
        hit_before:
          limited && left.has(key)
            ? null
            : hit(
                left.get(key),
                before.map((x) => x[0]),
              ),
        hit_after:
          limited && right.has(key)
            ? null
            : hit(
                right.get(key),
                after.map((x) => x[0]),
              ),
        executed_before: left.has(key),
        executed_after: right.has(key),
        before_lines: before.map((x) => x[0]),
        after_lines: after.map((x) => x[0]),
        before_text: before.flatMap((x) => (x[2] == null ? [] : [x[2]])),
        after_text: after.flatMap((x) => (x[2] == null ? [] : [x[2]])),
      })
    }
  if (code_changes.some((e) => e.alignment_limited)) warnings.push('SOURCE_ALIGNMENT_LIMIT')
  const summary = {
    code_changes: code_changes.length,
    total_base_ms: a.duration_ms,
    total_target_ms: b.duration_ms,
    ...timing(a.duration_ms, b.duration_ms, config, comparable),
    unchanged: 0,
    unresolved: 0,
    ambiguous: 0,
    unscored_edges: 0,
    changed: 0,
    error: 0,
    added: 0,
    removed: 0,
    input_drifts: nodes.filter((n) => n.io_diff.input_changed).length,
    output_drifts: nodes.filter((n) => n.io_diff.output_changed).length,
    latency_regressions: nodes.filter((n) => n.latency.regressed).length,
    edges_added: edges.filter((e) => e.status === 'added').length,
    edges_removed: edges.filter((e) => e.status === 'removed').length,
  }
  const diagnostics: Report['diagnostics'] = {
    errors: [],
    same_input_drift: [],
    upstream_drift: [],
    slowest_regression: null,
  }
  const drifts = new Set(nodes.filter((n) => n.io_diff.output_changed).map((n) => n.node_id))
  const start = (n: Item) => (n.target || n.base)!.start_us
  let worst = 0
  for (const n of [...nodes].sort((a, b) => start(a) - start(b) || cmp(a.node_id, b.node_id))) {
    summary[n.status]++
    if (n.status === 'error') diagnostics.errors.push(n.node_id)
    if (n.latency.regressed && n.latency.delta_ms! > worst) {
      diagnostics.slowest_regression = n.node_id
      worst = n.latency.delta_ms!
    }
    if (!n.io_diff.output_changed) continue
    if (n.io_diff.input_changed) {
      const parents = n.topology.parents_after.filter((p) => drifts.has(p))
      if (parents.length) diagnostics.upstream_drift.push({ node_id: n.node_id, parents })
    } else if (
      n.io_diff.comparable &&
      !n.io_diff.ignored.some((p) => p === '/input' || p.startsWith('/input/')) &&
      [n.base, n.target].every(
        (r) =>
          r &&
          !r.capture_warnings?.length &&
          r.input !== null &&
          !JSON.stringify(r.input).includes('[REDACTED]'),
      )
    ) {
      diagnostics.same_input_drift.push(n.node_id)
    }
  }
  if (edges.some((e) => !e.layout)) warnings.push('HISTORICAL_CYCLE')
  if (nodes.some((n) => n.io_diff.input_truncated || n.io_diff.output_truncated))
    warnings.push('OPS_TRUNCATED')
  if (
    [...base.nodes, ...target.nodes].some(
      (n) => n.capture_warnings?.length || n.capture_gaps?.input || n.capture_gaps?.output,
    )
  )
    warnings.push('LIMITED_CAPTURE')
  if (b.status === 'error') warnings.push('TARGET_RUN_FAILED')
  return {
    schema_version: 1,
    code_changes,
    base_run: a,
    target_run: b,
    summary,
    config,
    nodes,
    edges,
    warnings,
    timing_check,
    diagnostics,
  }
}

function metrics(a: Stats, b: Stats, config: Config, comparable: boolean, minimum: number) {
  const p = (key: 'p50' | 'p95'): Timing =>
    timing(a[key] ?? undefined, b[key] ?? undefined, config, comparable)
  const p50 = p('p50'),
    p95 = p('p95')
  const signal = !a.n
    ? 'added'
    : !b.n
      ? 'removed'
      : !comparable
        ? 'incomparable'
        : Math.min(a.n, b.n) < minimum
          ? 'insufficient'
          : p50.regressed && p95.regressed
            ? 'regression'
            : p50.regressed || p95.regressed
              ? 'watch'
              : 'stable'
  return { base: a, target: b, p50, p95, signal }
}

function trends(q: URLSearchParams, cfg: Config) {
  const limit = Number(q.get('limit') ?? 20)
  const minimum = Number(q.get('min_samples') ?? 5)
  if (!positive(limit) || limit > 200) fail('INVALID_LIMIT')
  if (!positive(minimum) || minimum < 2) fail('INVALID_MIN_SAMPLES')
  const pick = (k: string) =>
    runs
      .filter((r) => r.meta.version === q.get(k) && r.meta.case_id === (q.get('case') ?? 'default'))
      .slice(0, limit)
  const a = pick('base'),
    b = pick('target')
  if (!a.length || !b.length) fail('NO_SAMPLES')
  if (q.get('base') === q.get('target')) fail('SAME_VERSION')
  if (new Set([...a, ...b].map((r) => r.meta.run_id)).size !== a.length + b.length)
    fail('DUPLICATE_RUN_ID')
  const { timing_check, warnings } = checkTiming([...a, ...b])
  const comparable = timing_check.status !== 'incomparable'
  const index = new Map([...a, ...b].flatMap((r) => r.nodes.map((n) => [n.node_id, n.name] as const)))
  const stats = (items: Run[], key?: string): Stats => {
    const data = items.flatMap((r) =>
      key
        ? r.nodes
            .filter((n) => n.node_id === key)
            .map((n) => ({ ms: n.latency_ms, bad: n.status === 'error' }))
        : [{ ms: r.meta.duration_ms, bad: r.meta.status === 'error' }],
    )
    data.sort((x, y) => x.ms - y.ms)
    const at = (p: number) => data[Math.ceil(p * data.length) - 1]?.ms ?? null
    return { n: data.length, p50: at(0.5), p95: at(0.95), errors: data.filter((x) => x.bad).length }
  }
  return {
    case_id: q.get('case') ?? 'default',
    base_version: q.get('base'),
    target_version: q.get('target'),
    min_samples: minimum,
    threshold_pct: cfg.threshold_pct,
    min_delta_ms: cfg.min_delta_ms,
    timing_check,
    warnings,
    overall: metrics(stats(a), stats(b), cfg, comparable, minimum),
    nodes: [...index.keys()].sort(cmp).map((node_id) => ({
      node_id,
      name: index.get(node_id),
      ...metrics(stats(a, node_id), stats(b, node_id), cfg, comparable, minimum),
    })),
  }
}

export function localRequest(url: string, body?: Preview) {
  const [path, query] = url.split('?'),
    q = new URLSearchParams(query)
  const config: Config = {
    threshold_pct: Number(q.get('threshold_pct') ?? 20),
    min_delta_ms: Number(q.get('min_delta_ms') ?? 0),
    ignore: [...new Set(q.getAll('ignore'))].sort(cmp),
  }
  const select = (k: string) => runs.find((r) => r.meta.run_id === q.get(k)) || fail('RUN_NOT_FOUND')
  if (path === '/api/runs')
    return { runs: runs.map((r) => r.meta), base: 'demo-v1', target: 'demo-v2', issues: [], demo: true }
  if (path === '/api/trends') return trends(q, config)
  if (path === '/api/diff') return compare(select('base'), select('target'), config)
  if (path === '/api/preview' && body) return compare(read(body.base), read(body.target), config)
  return fail('UNKNOWN_OPERATION')
}
