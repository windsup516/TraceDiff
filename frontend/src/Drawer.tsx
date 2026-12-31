import { useMemo, useState, type ReactNode } from 'react'
import { ArrowRight, ChevronRight, EyeOff, ListTree, TriangleAlert } from 'lucide-react'
import { diffWordsWithSpace } from 'diff'
import { Badge, CopyButton, Delta, displayName, Modal, num, reason, useT } from './core'
import { captureGaps, frameOnly, missingReturn } from './evidence'
import { ProfilePanel } from './Profile'
import { splitLines } from './sequence'
import type { Field, Item, Json, Op, Report, Side, Tab } from './types'

type Row = { left?: string; right?: string; path: string; changed?: boolean; hint?: string }
type Value = Json | undefined
const isObject = (v: Value): v is Record<string, Json> =>
  v !== null && typeof v === 'object' && !Array.isArray(v)
const ptr = (k: string) => k.replaceAll('~', '~0').replaceAll('/', '~1')
const pretty = (v: Value) => JSON.stringify(v, null, 2) ?? ''
const sides = ['base', 'target'] as const
function textRows(op: Op): Row[] {
  const left = splitLines(String(op.before)),
    right = splitLines(String(op.after))
  const rows: Row[] = []
  for (const l of op.lines || []) {
    const [i, j] = l.base,
      [k, m] = l.target
    for (let offset = 0; offset < Math.max(j - i, m - k); offset++) {
      const a = i + offset < j ? left[i + offset] : undefined
      const b = k + offset < m ? right[k + offset] : undefined
      const end = /(?:\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029])$/
      const showEnd = a !== b && a?.replace(end, '') === b?.replace(end, '')
      const line = (value: string | undefined) =>
        value?.replace(end, (suffix) =>
          showEnd
            ? JSON.stringify(suffix)
                .slice(1, -1)
                .replace(
                  /[\x85\u2028\u2029]/g,
                  (c) => '\\u' + c.charCodeAt(0).toString(16).padStart(4, '0'),
                )
            : '',
        )
      rows.push({ left: line(a), right: line(b), path: op.path, changed: l.op !== 'equal' })
      if (rows.length > 3000) return rows
    }
  }
  return rows
}
function buildRows(a: Value, b: Value, edits: Op[]): Row[] {
  const ops = new Map(edits.map((op) => [op.path, op]))
  const out: Row[] = []
  const walk = (
    l: Value,
    r: Value,
    path: string,
    depth: number,
    key?: string,
    lastL = true,
    lastR = true,
  ) => {
    if (out.length > 3000) return
    const pad = '  '.repeat(depth)
    const prefix = pad + (key === undefined ? '' : JSON.stringify(key) + ': ')
    const suffixL = lastL ? '' : ',',
      suffixR = lastR ? '' : ','
    const op = ops.get(path)
    if (typeof l === 'string' && typeof r === 'string' && op?.lines && depth === 0) {
      out.push(...textRows(op))
    } else if ((isObject(l) && isObject(r)) || (Array.isArray(l) && Array.isArray(r))) {
      const array = Array.isArray(l),
        start = array ? '[' : '{',
        end = array ? ']' : '}'
      const keys = Array.from(new Set([...Object.keys(l), ...Object.keys(r)]))
      if (!array) keys.sort()
      out.push({ left: prefix + start, right: prefix + start, path })
      const kl = keys.filter((k) => Object.hasOwn(l, k)).at(-1),
        kr = keys.filter((k) => Object.hasOwn(r, k)).at(-1)
      for (const k of keys) {
        const val = (v: Json) =>
          Object.hasOwn(v as object, k) ? (v as Record<string, Json>)[k] : undefined
        walk(val(l), val(r), path + '/' + ptr(k), depth + 1, array ? undefined : k, k === kl, k === kr)
        if (out.length > 3000) break
      }
      out.push({ left: pad + end + suffixL, right: pad + end + suffixR, path })
    } else {
      const format = (v: Value, end: string) =>
        v === undefined ? [] : (prefix + pretty(v).replaceAll('\n', '\n' + pad) + end).split('\n')
      const al = format(l, suffixL),
        ar = format(r, suffixR)
      for (let i = 0; i < Math.max(al.length, ar.length) && out.length <= 3000; i++) {
        out.push({
          left: al[i],
          right: ar[i],
          path,
          changed: !!op || a === undefined || b === undefined,
        })
      }
    }
  }
  walk(a, b, '', 0)
  return out
}
function inline(left: string | undefined, right: string | undefined, changed: boolean | undefined) {
  if (!changed || !left || !right || left.length + right.length > 2000) return [left, right]
  const changes = diffWordsWithSpace(left, right)
  const side = (before: boolean) =>
    changes.map((part, i) => {
      if (before ? part.added : part.removed) return null
      return part.added || part.removed ? <mark key={i}>{part.value}</mark> : part.value
    })
  return [side(true), side(false)]
}
function CodeDiff({
  item,
  field,
  toggleIgnore,
}: {
  item: Item
  field: Field
  toggleIgnore: (p: string) => void
}) {
  const t = useT()
  const [only, setOnly] = useState(false)
  const ops = item.io_diff[(field + '_ops') as 'input_ops' | 'output_ops']
  const multi = [item.base, item.target].some((n) => (n?.profile?.io_count || 0) > 1)
  const value = (n: Item['base']) => (multi && n?.profile?.io_count === 1 ? [n[field]] : n?.[field])
  const left = value(item.base),
    right = value(item.target)
  const lines = useMemo(() => {
    let l = 0,
      r = 0
    return buildRows(left, right, ops).map((row) => ({
      ...row,
      numL: row.left !== undefined ? ++l : null,
      numR: row.right !== undefined ? ++r : null,
    }))
  }, [left, right, ops])
  const both = !!(item.base && item.target)
  const hidden = lines.length > 3000
  const ignored = item.io_diff.ignored.filter(
    (p) => p === '/' + field || p.startsWith('/' + field + '/'),
  )
  const present = [item.base, item.target].filter((n) => n !== null)
  const incomplete = field === 'input' ? item.io_diff.input_incomplete : item.io_diff.output_incomplete
  const gaps = new Set(present.flatMap((n) => captureGaps(n, field, multi, item.io_diff.sample_prefix)))
  const count = t(ops.length + ' 处已确认变化', ops.length + ' confirmed edits')
  function summary() {
    if (!both) return t('仅单侧有记录', 'One run only')
    if (item.alignment?.method === 'position')
      return t('仅按顺序展示，未判定 I/O 差异', 'Positional preview only; I/O not scored')
    if (present.some((n) => n.process)) {
      if (field === 'input')
        return t('进程模式不保存参数或标准输入。', 'Process mode does not record arguments or stdin.')
      if (item.base?.process?.stdout !== item.target?.process?.stdout)
        return t('标准输出采集格式不同，未判定差异。', 'Stdout formats differ; output not scored.')
      if (!item.target?.process?.stdout)
        return t(
          '进程仅记录计时和退出码。查看子步骤，或使用 --stdout json。',
          'Timing and exit code only. Inspect child steps or use --stdout json.',
        )
    }
    if (present.some(frameOnly))
      return t(
        '模块和类体只记录执行过程，不计入业务 I/O。',
        'Module and class frames do not provide business I/O.',
      )
    if (present.some((n) => n.capture_warnings?.includes('METADATA_ONLY')))
      return t('仅元数据，无有效 I/O 对比', 'Metadata only; I/O not scored')
    if (field === 'output' && present.some((n) => n.error))
      return t('执行失败，跳过输出判定', 'Failed call: output not scored')
    if (field === 'output' && present.some(missingReturn))
      return t('未获得完整返回值，跳过输出判定', 'Return value unavailable; output not scored')
    if (incomplete)
      return (
        (ops.length ? count + ' · ' : '') +
        (field === 'input'
          ? t('输入采集不完整，不能确认输入一致', 'Incomplete input; equality unverified')
          : t('输出采集不完整，不能确认输出一致', 'Incomplete output; equality unverified'))
      )
    return ops.length
      ? t(ops.length + ' 处变化', ops.length + ' edits')
      : t('没有计入差异的字段', 'No scored changes')
  }
  const visible = (only ? lines.filter((row) => row.changed) : lines).slice(0, 3000)
  return (
    <>
      <div className="diff-top">
        <span>{summary()}</span>
        {!!ops.length && (
          <label className="inline-flex items-center gap-2">
            <input type="checkbox" checked={only} onChange={(e) => setOnly(e.target.checked)} />
            {t('仅显示变化', 'Changes only')}
          </label>
        )}
      </div>
      {incomplete && gaps.size > 0 && (
        <p className="warning-text gap-note">
          {t('以下路径采集不完整，未参与判定：', 'Not scored due to capture gaps: ')}
          <code>
            {Array.from(gaps)
              .slice(0, 6)
              .map((p) => '/' + field + p)
              .join(', ')}
          </code>
          {gaps.size > 6 && ' +' + (gaps.size - 6)}
        </p>
      )}
      {item.io_diff.sample_prefix && (
        <p className="warning-text">
          {t(
            '仅对比前 ' + item.io_diff.sample_prefix + ' 次调用范围内的样本，后续值未参与判定。',
            'Only the first ' +
              item.io_diff.sample_prefix +
              ' calls are in scope. Later values were not scored.',
          )}
        </p>
      )}
      {!(both && present.every(frameOnly)) && (
        <div className="diff-code">
          <div className="pair-head">
            {sides.map((side) => (
              <div key={side}>
                <strong>{side === 'base' ? t('基准', 'Base') : t('目标', 'Target')}</strong>
                {item[side] && <CopyButton value={pretty(side === 'base' ? left : right)} />}
              </div>
            ))}
          </div>
          <div className="code-body">
            {visible.map((row, i) => {
              const [a, b] = inline(row.left, row.right, row.changed)
              return (
                <div
                  className={'code-line ' + (row.changed ? 'edits' : gaps.has(row.path) ? 'gap' : '')}
                  key={i}
                  title={row.path || '/'}
                >
                  <div className={row.numL === null ? 'absent' : 'left'}>
                    <i>
                      {row.numL}
                      {row.changed && row.numL !== null ? ' −' : ''}
                    </i>
                    <code>{a}</code>
                  </div>
                  <div className={row.numR === null ? 'absent' : 'right'}>
                    <i>
                      {row.numR}
                      {row.changed && row.numR !== null ? ' +' : ''}
                    </i>
                    <code>{b}</code>
                  </div>
                </div>
              )
            })}
          </div>
        </div>
      )}
      {hidden && (
        <p>
          {t(
            '界面最多展示 3,000 行，复制或导出 JSON 可查看完整数据。',
            'Showing up to 3,000 lines. Copy or export JSON to inspect the full payload.',
          )}
        </p>
      )}
      {ops.length > 0 && (
        <div className="ops">
          <h3>
            <ListTree size={16} />
            {t('变更路径', 'Changed paths')}
          </h3>
          {ops.slice(0, 60).map((op) => (
            <div key={op.path} className="op">
              <span>{op.op}</span>
              <code>{'/' + field + op.path}</code>
              <button
                className="btn quiet small-btn"
                onClick={() => toggleIgnore('/' + field + op.path)}
              >
                <EyeOff size={13} />
                {t('全局忽略', 'Ignore globally')}
              </button>
            </div>
          ))}
        </div>
      )}
      {ignored.length > 0 && (
        <p>
          {t('已按规则忽略，原始值仍可见：', 'Ignored by rules; raw values remain visible: ')}
          {ignored.slice(0, 10).join(', ')}
        </p>
      )}
    </>
  )
}

export function Details({
  item,
  diff,
  initial,
  close,
  select,
  ignore,
}: {
  item: Item
  diff: Report
  initial?: Tab
  close: () => void
  select: (n: Item) => void
  ignore: (p: string) => void
}) {
  const t = useT()
  const profiled = Boolean(item.target?.profile || item.base?.profile)
  const [tab, setTab] = useState<Tab>(
    initial ||
      (item.target?.error || item.base?.error
        ? 'error'
        : profiled
          ? 'profile'
          : item.io_diff.input_changed && !item.io_diff.output_changed
            ? 'input'
            : item.reasons.includes('parents_changed') && !item.io_diff.output_changed
              ? 'topology'
              : 'output'),
  )
  const tabs: Record<Tab, string> = {
    profile: t('代码与耗时', 'Code & timing'),
    input: t('输入', 'Input'),
    output: t('输出', 'Output'),
    topology: t('拓扑', 'Topology'),
    error: t('异常栈', 'Error'),
  }
  const captured = [
    ...new Set([...(item.base?.capture_warnings || []), ...(item.target?.capture_warnings || [])]),
  ]
  function sideCards(make: (side: Side) => ReactNode) {
    return (
      <div className="side-cards">
        {sides.map((side) => (
          <section key={side}>
            <h3>
              {side === 'base' ? t('基准', 'Base') : t('目标', 'Target')} ·{' '}
              {diff[side === 'base' ? 'base_run' : 'target_run'].version}
            </h3>
            {item[side] ? make(side) : <p>{t('此次未执行', 'Not observed')}</p>}
          </section>
        ))}
      </div>
    )
  }
  return (
    <Modal drawer title={displayName(item, t)} onClose={close}>
      <div className="detail-summary">
        <div className="flex items-center gap-3 flex-wrap">
          <Badge state={item.status} />
          <code>{item.node_id}</code>
          {(item.base?.process || item.target?.process) && (
            <span className="subtle">
              {t('退出码', 'Exit code')} {item.base?.process?.exit_code ?? '—'} →{' '}
              {item.target?.process?.exit_code ?? '—'}
            </span>
          )}
          <span className="subtle">{item.reasons.map((x) => reason(x, t)).join(' · ')}</span>
        </div>
        <div className="detail-time">
          <span>{diff.base_run.version}</span>
          <strong>{num(item.base?.latency_ms)} ms</strong>
          <ArrowRight size={18} />
          <span>{diff.target_run.version}</span>
          <strong>{num(item.target?.latency_ms)} ms</strong>
          <Delta time={item.latency} />
        </div>
        {diff.diagnostics.same_input_drift.includes(item.node_id) && (
          <p className="detail-clue">
            {t(
              '记录的输入相同，但输出不同。优先核对本节点的实现、配置与外部依赖。',
              'Recorded inputs match but outputs differ. Check this step, its configuration and external dependencies.',
            )}
          </p>
        )}
        {diff.diagnostics.upstream_drift
          .filter((r) => r.node_id === item.node_id)
          .map((r) => (
            <p className="detail-clue" key={r.node_id}>
              {t(
                '输入与输出均变化，以下直接上游也有输出变化：',
                'Both I/O changed. These parents also changed their output: ',
              )}
              {r.parents.map((id) => (
                <button key={id} onClick={() => select(diff.nodes.find((n) => n.node_id === id)!)}>
                  {id} ↗
                </button>
              ))}
            </p>
          ))}
        {item.alignment && (
          <p className="subtle">
            {t('同名调用对齐依据：', 'Repeated calls matched by: ')}
            {
              {
                input: t('唯一输入', 'unique input'),
                parent: t('已对齐的直接上游', 'resolved parent'),
                parent_input: t('同一上游下的唯一输入', 'unique input within parent'),
                position: t('顺序占位，未确认', 'position only, unverified'),
              }[item.alignment.method]
            }
          </p>
        )}
        {captured.length > 0 && (
          <div className="warning-text">
            {t('有限采集', 'Limited capture')}: {captured.map((x) => reason(x, t)).join(' · ')}
            {captured.includes('SAMPLED_IO') && (
              <span>
                {' · '}
                {t('已记录 / 总调用：', 'Recorded / calls: ')}
                {sides
                  .map((k) =>
                    item[k]?.profile ? item[k]!.profile!.io_count + '/' + item[k]!.profile!.calls : '—',
                  )
                  .join(' → ')}
              </span>
            )}
          </div>
        )}
      </div>
      <div className="detail-tabs">
        {(Object.keys(tabs) as Tab[]).map((k) => {
          if (k === 'profile' && !profiled) return null
          const count =
            k === 'input'
              ? item.io_diff.input_ops.length
              : k === 'output'
                ? item.io_diff.output_ops.length
                : k === 'error'
                  ? Number(!!item.base?.error) + Number(!!item.target?.error)
                  : 0
          return (
            <button key={k} aria-pressed={tab === k} onClick={() => setTab(k)}>
              {tabs[k]}
              {count > 0 && <span className="count">{count}</span>}
            </button>
          )
        })}
      </div>
      <div className="dialog-body detail-body">
        {tab === 'profile' && profiled && (
          <ProfilePanel key={diff.target_run.run_id} diff={diff} item={item} selectItem={select} />
        )}
        {(tab === 'input' || tab === 'output') && (
          <CodeDiff key={tab} item={item} field={tab} toggleIgnore={ignore} />
        )}
        {tab === 'error' &&
          sideCards((side) => {
            const err = item[side]?.error
            return err ? (
              <div className="error-block">
                <h4>
                  <TriangleAlert size={16} />
                  {err.type}
                </h4>
                <p>{err.message}</p>
                <pre>{err.stack}</pre>
                <CopyButton value={err.stack} />
              </div>
            ) : (
              <p>{t('未记录异常', 'No error recorded')}</p>
            )
          })}
        {tab === 'topology' &&
          sideCards((side) => {
            const raw = item[side]!
            const keys = (n: Item) =>
              side === 'base' ? n.topology.parents_before : n.topology.parents_after
            const groups = [
              { label: t('直接上游', 'Parents'), ids: keys(item) },
              {
                label: t('直接下游', 'Children'),
                ids: diff.nodes.filter((n) => keys(n).includes(item.node_id)).map((n) => n.node_id),
              },
            ]
            return (
              <>
                <p>
                  {raw.name} · +{num(raw.start_us / 1000)} ms
                </p>
                {groups.map((g) => (
                  <div key={g.label} className="relations">
                    <h4>{g.label}</h4>
                    {!g.ids.length && <p>—</p>}
                    {g.ids.map((id) => {
                      const n = diff.nodes.find((n) => n.node_id === id)!
                      return (
                        <button key={id} onClick={() => select(n)}>
                          {displayName(n, t)}
                          <ChevronRight size={14} />
                        </button>
                      )
                    })}
                  </div>
                ))}
                {!!Object.keys(raw.tags || {}).length && <pre>{pretty(raw.tags!)}</pre>}
              </>
            )
          })}
      </div>
    </Modal>
  )
}
