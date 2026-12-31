import { useMemo, useState } from 'react'
import { Activity, ChevronRight, FileCode2, FileDiff, Timer } from 'lucide-react'
import { displayName, Modal, num, signed, useT } from './core'
import type { CodeEdit, Item, Profile, RawNode, Report, Side, SourceSymbol, Tab } from './types'
import { executionScope, missedLines } from './evidence'
import './profile.css'

// The runner rounds line events to whole microseconds. A hit with zero recorded
// microseconds is different from an unobserved line.
const lineTime = (us: number) => (us === 0 ? '<0.001' : num(us / 1000)) + ' ms'

function ChangedLines({ edit, item }: { edit: CodeEdit; item?: Item }) {
  const t = useT()
  const bindings = edit.bindings_after ?? edit.bindings_before ?? []
  const scopes = [
    ...new Set(
      bindings.map(
        ([, phase, name]) =>
          (phase === 'decorator' ? t('装饰器', 'Decorator') : t('定义阶段', 'Definition')) +
          ' · ' +
          name,
      ),
    ),
  ]
  return (
    <div className="source-panel">
      <h3>
        <FileDiff size={16} />
        {t('修改位置', 'Source changes')}
        <code>{edit.file}</code>
      </h3>
      {!!scopes.length && (
        <p className="binding-note">
          <strong>
            {scopes.slice(0, 3).join(' / ')}
            {scopes.length > 3 ? ' +' + (scopes.length - 3) : ''}
          </strong>
          {t(
            '这里的命中表示外层执行了定义或装饰器，不代表函数体被调用。',
            'The enclosing scope evaluated a definition or decorator. This does not establish a call to the function body.',
          )}
        </p>
      )}
      {edit.executed_after &&
        edit.after_lines.length > 0 &&
        (edit.hit_after === null || !!edit.unknown_after?.length) && (
          <p className="warning-text">
            {t(
              '部分修改行没有独立的执行证据，不能据此判为未命中。',
              'Some edited lines lack independent evidence. They are not counted as misses.',
            )}
          </p>
        )}
      {missedLines(edit).length > 0 && (
        <p className="warning-text">
          {t(
            '部分修改行未命中，请检查分支覆盖。',
            'Some edited lines had no observed hit. Check the branch coverage.',
          )}
        </p>
      )}
      {(['before', 'after'] as const).map((k) => {
        const lines = edit[k === 'before' ? 'before_lines' : 'after_lines']
        const text = edit[k === 'before' ? 'before_text' : 'after_text']
        if (!lines.length) return null
        const mark = k === 'before' ? '−' : '+'
        const profile = item?.[k === 'before' ? 'base' : 'target']?.profile
        const unknown = new Set(k === 'before' ? edit.unknown_before : edit.unknown_after)
        const measured = edit.alignment_limited ? [] : profile?.line_metrics || []
        const hits = !edit.alignment_limited && profile?.hit_lines ? new Set(profile.hit_lines) : null
        const byLine = new Map(measured.map((row) => [row[0], row]))
        return (
          <div key={k} className={'change-' + k}>
            {lines.slice(0, 100).map((line, i) => {
              const row = byLine.get(line)
              return (
                <div key={line} className="source-line">
                  <span>
                    {mark} {line}
                  </span>
                  <code>{text[i]}</code>
                  {unknown.has(line) && (
                    <span className="line-time">{t('不可观测', 'Unobservable')}</span>
                  )}
                  {!unknown.has(line) && hits && (
                    <span className="line-time">
                      {hits.has(line) ? t('已命中', 'Hit') : t('未命中', 'Not hit')}
                    </span>
                  )}
                  {!unknown.has(line) && measured.length > 0 && (
                    <span className="line-time" title={t('执行次数 · 自身耗时', 'Hits · self time')}>
                      {row ? '×' + row[1] + ' · ' + lineTime(row[2]) : t('无行事件', 'Not hit')}
                    </span>
                  )}
                </div>
              )
            })}
            {lines.length > 100 && <small>+{lines.length - 100}</small>}
          </div>
        )
      })}
      {!edit.before_text.length && !edit.after_text.length && (
        <p>
          {t(
            '未保存源代码。可用 --source 在本机保留代码片段。',
            'Only line fingerprints were recorded. Use --source locally for code snippets.',
          )}
        </p>
      )}
    </div>
  )
}

export function SourcePanel({
  diff,
  choose,
}: {
  diff: Report
  choose: (item: Item, tab?: Tab) => void
}) {
  const t = useT()
  const [cold, open] = useState<CodeEdit | null>(null)
  const [max, limit] = useState(8)
  const index = useMemo(() => new Map(diff.nodes.map((n) => [n.node_id, n])), [diff])
  const rows = diff.code_changes || []
  if (!rows.length) return null
  const sortableDelta = (key: string) => {
    const latency = index.get(key)?.latency
    return latency?.trend === 'incomparable' ? null : latency?.delta_ms
  }
  const sorted = [...rows].sort(
    (a, b) =>
      Number(b.executed_after) - Number(a.executed_after) ||
      Math.abs(sortableDelta(b.node_id) || 0) - Math.abs(sortableDelta(a.node_id) || 0),
  )
  return (
    <div className="panel edit-panel">
      <span className="edit-heading">
        <FileCode2 size={16} />
        {t('代码改动', 'Code edits')} <b className="count">{rows.length}</b>
      </span>
      {sorted.slice(0, max).map((c) => {
        const n = index.get(c.node_id)
        const delta = sortableDelta(c.node_id)
        const label =
          c.kind === 'removed'
            ? t('已删除', 'Deleted')
            : !c.executed_after
              ? t('未执行', 'Not run')
              : c.after_lines.length &&
                  !missedLines(c).length &&
                  (c.hit_after === null || c.unknown_after?.length)
                ? t('行命中未知', 'Line hits unknown')
                : c.after_lines.length && c.hit_after?.length === 0
                  ? t('修改行未命中', 'No line hit')
                  : c.hit_after != null && c.hit_after.length < c.after_lines.length
                    ? c.hit_after.length + '/' + c.after_lines.length + t(' 行命中', ' lines hit')
                    : c.kind === 'added'
                      ? t('新增', 'New')
                      : delta == null
                        ? t('已执行', 'Ran')
                        : signed(delta) + ' ms'
        return (
          <button
            key={c.node_id}
            className="edit-pill"
            title={c.file + ': ' + (c.after_lines.length ? c.after_lines : c.before_lines).join(', ')}
            data-edit={c.name}
            onClick={() => (n ? choose(n, 'profile') : open(c))}
          >
            <code>{c.name}</code>
            {!!c.bindings_after?.length && (
              <span>
                {c.bindings_after[0][1] === 'decorator'
                  ? t('装饰器', 'Decorator')
                  : t('定义阶段', 'Definition')}
              </span>
            )}
            <span className={delta != null && delta !== 0 ? (delta < 0 ? 'gain' : 'cost') : ''}>
              {label}
            </span>
            <ChevronRight size={13} />
          </button>
        )
      })}
      {rows.length > max && (
        <button className="btn quiet small-btn" onClick={() => limit(max + 40)}>
          +{rows.length - max}
        </button>
      )}
      {cold && (
        <Modal wide title={cold.name} onClose={() => open(null)}>
          <div className="dialog-body stack">
            <p>
              {cold.kind === 'removed'
                ? t(
                    '目标版本中已删除该符号，没有目标耗时或输出。',
                    'This symbol was removed. There is no target timing or output.',
                  )
                : t(
                    '这段代码有修改，但两次都没有执行。没有耗时或输出可比，请补一个能走到该分支的用例。',
                    'The code changed but neither run reached it. Add a case that exercises this branch to measure it.',
                  )}
            </p>
            <ChangedLines edit={cold} />
          </div>
        </Modal>
      )}
    </div>
  )
}

export function ProfilePanel({
  diff,
  item,
  selectItem,
}: {
  diff: Report
  item: Item
  selectItem: (n: Item) => void
}) {
  const t = useT()
  const a = item.base?.profile,
    b = item.target?.profile
  const change = diff.code_changes?.find((x) => x.node_id === item.node_id)
  const metrics: [string, (p: Profile, r: RawNode) => string][] = [
    [t('调用次数', 'Calls'), (p) => String(p.calls)],
    [t('累计耗时', 'Inclusive'), (_, r) => num(r.latency_ms) + ' ms'],
    [t('自身耗时', 'Self time'), (p) => num(p.self_ms) + ' ms'],
    [t('平均每次', 'Mean / call'), (p) => num(p.mean_ms) + ' ms'],
    [
      t('最慢一次', 'Slowest'),
      (p) => num(p.max_ms) + ' ms' + (p.max_call && p.calls > 1 ? ' · #' + p.max_call : ''),
    ],
  ]
  const [preferred, select] = useState<Side>('target')
  const side = !a ? 'target' : !b ? 'base' : preferred
  const p = side === 'target' ? b : a
  const code = useMemo(() => {
    const map = new Map<number, string>()
    let symbol: SourceSymbol | undefined
    for (const n of diff.nodes) {
      symbol = n[side]?.source_index?.find((v) => v.id === item.node_id)
      if (symbol) break
    }
    for (const [line, , text] of symbol?.lines || []) if (text) map.set(line, text)
    return map
  }, [diff, item, side])
  const scope = executionScope(item[side])
  const unknownLines = new Set(p?.unobservable_lines)
  const measured = p?.line_metrics || []
  const hits = p?.hit_lines ? new Set(p.hit_lines) : null
  const highest = measured.reduce((max, row) => Math.max(max, row[2]), 1)
  const lines = side === 'base' ? change?.before_lines : change?.after_lines
  const [sort, hot] = useState(false)
  const costs = new Map(measured.map((row) => [row[0], row]))
  const numbers = [
    ...new Set([
      ...(hits || measured.map((r) => r[0])),
      ...(hits || measured.length ? lines || [] : []),
    ]),
  ]
  const seen = new Set(lines)
  const index = useMemo(() => new Map(diff.nodes.map((n) => [n.node_id, n])), [diff])
  const callers = Object.keys(p?.callers || {}).filter((k) => index.has(k))
  const samples = Math.max(a?.call_us?.length || 0, b?.call_us?.length || 0)
  const peak = Math.max(1, ...(a?.call_us || []), ...(b?.call_us || []))
  numbers.sort((x, y) => (!hits && sort ? (costs.get(y)?.[2] || 0) - (costs.get(x)?.[2] || 0) : x - y))
  return (
    <>
      <div className="function-metrics">
        <h3>
          <Timer size={16} />
          {scope === 'module'
            ? t('模块执行', 'Module execution')
            : scope === 'class'
              ? t('类体执行', 'Class body')
              : t('函数耗时', 'Function profile')}
        </h3>
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>{t('指标', 'Metric')}</th>
                <th>{diff.base_run.version}</th>
                <th>{diff.target_run.version}</th>
              </tr>
            </thead>
            <tbody>
              {metrics.map(([label, render]) => (
                <tr key={label}>
                  <td>{label}</td>
                  <td>{a ? render(a, item.base!) : '—'}</td>
                  <td>{b ? render(b, item.target!) : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p>
          {t(
            '累计包含子调用，自身耗时扣除了已跟踪的子函数。测量会引入开销，不能把父子耗时相加。',
            'Inclusive time includes children. Self time excludes observed child functions. Tracing adds overhead; do not sum parent and child timings.',
          )}
        </p>
      </div>
      {change && <ChangedLines edit={change} item={item} />}
      {samples > 1 && (
        <details className="function-metrics calls">
          <summary>
            {t('每次调用耗时', 'Per-call timings')} · {samples}
          </summary>
          <p>
            {t(
              '按进入函数的先后对齐，最多 128 次。顺序改变时，请结合实际输入判断。',
              'Aligned by entry order, up to 128 calls. Check the inputs if the order changed.',
            )}
          </p>
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>#</th>
                  <th>{diff.base_run.version}</th>
                  <th>{diff.target_run.version}</th>
                  <th>Δ ms</th>
                </tr>
              </thead>
              <tbody>
                {Array.from({ length: samples }, (_, i) => {
                  const x = a?.call_us?.[i],
                    y = b?.call_us?.[i]
                  return (
                    <tr key={i}>
                      <td>{i + 1}</td>
                      {[x, y].map((v, j) => (
                        <td key={j}>
                          <span
                            className="costbar"
                            style={{ '--width': (100 * (v || 0)) / peak + '%' } as React.CSSProperties}
                          >
                            {v == null ? '—' : num(v / 1000) + ' ms'}
                          </span>
                        </td>
                      ))}
                      <td>
                        {x == null || y == null
                          ? '—'
                          : item.latency.trend === 'incomparable'
                            ? t('不可比', 'Not comparable')
                            : signed((y - x) / 1000)}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </details>
      )}
      {callers.length > 0 && (
        <div className="caller-list">
          <h3>
            {t('直接调用方', 'Direct callers')} ·{' '}
            {side === 'base' ? t('基准', 'Base') : t('目标', 'Target')}
          </h3>
          {callers.map((k) => {
            const caller = index.get(k)!
            return (
              <button className="edit-pill" key={k} onClick={() => selectItem(caller)}>
                <code>{displayName(caller, t)}</code>
                <span>×{p!.callers[k]}</span>
                {caller.io_diff.output_changed && (
                  <span className="cost">{t('输出变化', 'Output changed')}</span>
                )}
                <ChevronRight size={13} />
              </button>
            )
          })}
        </div>
      )}
      <div className="profile-lines">
        <div className="profile-switch">
          <h3>
            <Activity size={15} />
            {hits ? t('行命中记录', 'Line coverage') : t('逐行耗时', 'Line timings')}
          </h3>
          <div className="segmented">
            {(['base', 'target'] as const).map((k) => (
              <button
                key={k}
                disabled={!item[k]?.profile}
                onClick={() => select(k)}
                aria-pressed={side === k}
              >
                {k === 'base' ? t('基准', 'Base') : t('目标', 'Target')}
              </button>
            ))}
          </div>
        </div>
        {p && (
          <code>
            {p.file}:{p.line}–{p.end_line}
          </code>
        )}
        {hits && (
          <p>
            {t(
              '仅记录哪些行执行过，不统计次数和逐行耗时。',
              'Presence only. No line counts or timings were collected.',
            )}
          </p>
        )}
        {!hits && !measured.length ? (
          <p>
            {t(
              'Python 3.12+ 可用 --hits 标记执行过的行。使用 --lines 查看每行的执行次数和自身耗时。',
              'Use --hits for line presence (Python 3.12+) or --lines for per-line hit counts and self time.',
            )}
          </p>
        ) : (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>{t('行号', 'Line')}</th>
                  {code.size > 0 && <th>{t('代码', 'Source')}</th>}
                  <th>{hits ? t('是否命中', 'Observed') : t('次数', 'Hits')}</th>
                  {!hits && (
                    <th>
                      <button onClick={() => hot(!sort)}>
                        {t('自身耗时', 'Self time')} {sort ? '↓' : '↕'}
                      </button>
                    </th>
                  )}
                </tr>
              </thead>
              <tbody>
                {numbers.slice(0, 500).map((no) => {
                  const row = costs.get(no)
                  return (
                    <tr key={no} className={seen.has(no) ? 'touched' : ''}>
                      <td>{no}</td>
                      {code.size > 0 && (
                        <td>
                          <code>{code.get(no) || '—'}</code>
                        </td>
                      )}
                      <td>
                        {unknownLines.has(no)
                          ? t('不可观测', 'Unobservable')
                          : hits
                            ? hits.has(no)
                              ? t('已命中', 'Hit')
                              : t('未命中', 'Not hit')
                            : row
                              ? row[1]
                              : '—'}
                      </td>
                      {!hits && (
                        <td>
                          <span
                            style={
                              {
                                '--width': Math.min(100, (100 * (row?.[2] || 0)) / highest) + '%',
                              } as React.CSSProperties
                            }
                            className="costbar"
                          >
                            {unknownLines.has(no)
                              ? '—'
                              : row
                                ? lineTime(row[2])
                                : t('无行事件', 'Not hit')}
                          </span>
                        </td>
                      )}
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
        {numbers.length > 500 && (
          <p>
            {t(
              '展示前 500 行；完整记录可从 JSON 导出。',
              'First 500 rows shown. The JSON export includes all measurements.',
            )}
          </p>
        )}
      </div>
    </>
  )
}
