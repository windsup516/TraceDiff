import { missedLines } from './evidence'
import type { Config, Preview, Report } from './types'

export async function request<T>(url: string, signal?: AbortSignal, body?: Preview): Promise<T> {
  if (import.meta.env.MODE === 'standalone') {
    const { localRequest } = await import('./standalone')
    signal?.throwIfAborted()
    return localRequest(url, body) as T
  }
  const response = await fetch(url, {
    signal,
    ...(body
      ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
      : {}),
  })
  const result = await response.json()
  if (!response.ok)
    throw new Error(
      `${result.error?.code || response.status}: ${result.error?.message || response.statusText}`,
    )
  return result
}
export function loadDiff(pair: string[], config: Config, preview: Preview | null, signal?: AbortSignal) {
  const params = new URLSearchParams({
    threshold_pct: String(config.threshold_pct),
    min_delta_ms: String(config.min_delta_ms),
  })
  for (const key of config.ignore) params.append('ignore', key)
  if (!preview) {
    params.set('base', pair[0])
    params.set('target', pair[1])
  }
  return request<Report>(
    (preview ? '/api/preview?' : '/api/diff?') + params,
    signal,
    preview ?? undefined,
  )
}
export function download(name: string, data: string, type = 'text/plain') {
  const url = URL.createObjectURL(new Blob([data], { type }))
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = name
  anchor.click()
  setTimeout(() => URL.revokeObjectURL(url), 2000)
}
const esc = (s: string) => s.replace(/[\\|<>@&\x60\[\]\(\)!*_]/g, (x) => '&#' + x.charCodeAt(0) + ';')
export function markdown(diff: Report) {
  const s = diff.summary
  const hasProfile = diff.nodes.some((n) => n.base?.profile || n.target?.profile)
  const rows = diff.nodes.map((n) => [
    esc(n.node_id),
    n.status,
    n.base?.latency_ms ?? '—',
    n.target?.latency_ms ?? '—',
    n.latency.delta_ms ?? '—',
    n.latency.delta_pct == null ? '—' : Number(n.latency.delta_pct.toFixed(3)) + '%',
    [
      ...n.reasons,
      ...(n.alignment ? ['match: ' + n.alignment.method] : []),
      ...(n.io_diff.input_incomplete ? ['incomplete input'] : []),
      ...(n.io_diff.output_incomplete ? ['incomplete output'] : []),
    ].join(', '),
    ...(hasProfile
      ? ['calls', 'self_ms'].map((key) =>
          [n.base, n.target].map((raw) => raw?.profile?.[key as 'calls' | 'self_ms'] ?? '—').join(' / '),
        )
      : []),
  ])
  return [
    '# TraceDiff · ' + esc(diff.base_run.version) + ' → ' + esc(diff.target_run.version),
    'Case: ' +
      esc(diff.target_run.case_id) +
      ' · ' +
      s.total_base_ms +
      ' → ' +
      s.total_target_ms +
      ' ms',
    'Threshold: > ' + diff.config.threshold_pct + '% and > ' + diff.config.min_delta_ms + ' ms',
    'Warnings: ' +
      (diff.warnings.join(', ') || 'none') +
      (diff.timing_check.status === 'incomparable'
        ? ' · relative timing skipped (raw deltas only)'
        : diff.timing_check.status === 'unverified'
          ? ' · timing environment unverified'
          : '') +
      (s.ambiguous ? ' · position-only calls: I/O, timing and incident edges not scored' : '') +
      ' · ' +
      diff.config.ignore.length +
      ' ignore rules',
    ...(diff.code_changes.length
      ? [
          '| Code | Location | Edit | Target |',
          '|---|---|---|---|',
          ...diff.code_changes.map(
            (c) =>
              '| ' +
              esc(c.name) +
              ' | ' +
              esc(c.file) +
              ':' +
              (c.after_lines.length ? c.after_lines : c.before_lines).slice(0, 20).join(',') +
              ' | ' +
              c.kind +
              ' | ' +
              (c.kind === 'removed'
                ? 'removed'
                : !c.executed_after
                  ? 'not called'
                  : c.after_lines.length &&
                      !missedLines(c).length &&
                      (c.hit_after === null || c.unknown_after?.length)
                    ? 'line evidence incomplete'
                    : c.after_lines.length && c.hit_after?.length === 0
                      ? 'no line hit'
                      : c.hit_after?.length
                        ? c.hit_after.length + '/' + c.after_lines.length + ' lines hit'
                        : 'called') +
              ' |',
          ),
          '',
        ]
      : []),
    '| Node ID | State | Base ms | Target ms | Δ ms | Δ % | Findings |' +
      (hasProfile ? ' Calls (B/T) | Self ms (B/T) |' : ''),
    '|---|---|---:|---:|---:|---:|---|' + (hasProfile ? '---:|---:|' : ''),
    ...rows.map((row) => '| ' + row.join(' | ') + ' |'),
  ]
    .map((s, i) => (i < 4 ? s + '\n' : s))
    .join('\n')
}
