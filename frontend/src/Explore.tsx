import { useEffect, useState } from 'react'
import {
  ArrowDown,
  ArrowRight,
  ArrowUp,
  ChartGantt,
  ChartNoAxesCombined,
  ChevronRight,
  Search,
  Table2,
} from 'lucide-react'
import {
  Badge,
  Delta,
  displayName,
  nodeIcon,
  num,
  orderNodes,
  reason,
  signed,
  stateLabel,
  statuses,
  useT,
} from './core'
import type { Item, RawNode, Report, Trend, Metric, Tab } from './types'
import type { Filter } from './Controls'
import { request } from './api'

export function matches(n: Item, f: Filter) {
  if (f === 'all') return true
  if (f === 'affected') return n.status !== 'unchanged'
  if (f === 'drifts') return n.io_diff.output_changed
  if (f === 'regressions') return n.latency.regressed
  return n.status === f
}
type Props = {
  diff: Report
  filter: Filter
  change: (f: Filter) => void
  choose: (n: Item, tab?: Tab) => void
}
type Sort = 'chronological' | 'base' | 'target' | 'delta' | 'pct' | 'calls' | 'self'
function activeIntervals(r: RawNode): [number, number][] {
  return r.profile?.intervals.length ? r.profile.intervals : [[r.start_us, r.latency_ms * 1000]]
}
export function Explore({ diff, filter, change, choose }: Props) {
  const t = useT()
  const [view, set] = useState<'table' | 'waterfall'>('table')
  const [query, search] = useState('')
  const [sort, by] = useState<Sort>('chronological')
  const [desc, setDesc] = useState(true)
  const [count, more] = useState(100)
  const profiled = diff.nodes.some((n) => n.base?.profile || n.target?.profile)
  const rows = orderNodes(diff.nodes).filter(
    (n) =>
      matches(n, filter) &&
      [n.name, n.node_id, displayName(n, t)]
        .join(' ')
        .toLowerCase()
        .includes(query.toLowerCase().trim()),
  )
  let max = profiled ? 0.001 : Math.max(1, diff.summary.total_base_ms, diff.summary.total_target_ms)
  for (const node of diff.nodes)
    for (const r of [node.base, node.target]) {
      if (r)
        for (const [start, duration] of activeIntervals(r))
          max = Math.max(max, (start + duration) / 1000)
    }
  const value = (n: Item) =>
    sort === 'calls'
      ? n.target?.profile?.calls
      : sort === 'self'
        ? n.target?.profile?.self_ms
        : sort === 'base'
          ? n.base?.latency_ms
          : sort === 'target'
            ? n.target?.latency_ms
            : sort === 'pct'
              ? n.latency.delta_pct
              : n.latency.delta_ms
  if (sort !== 'chronological')
    rows.sort((a, b) => {
      const av = value(a),
        bv = value(b)
      return av == null ? (bv == null ? 0 : 1) : bv == null ? -1 : (av - bv) * (desc ? -1 : 1)
    })
  function column(label: string, key: Sort) {
    return (
      <th>
        <button
          onClick={() => {
            by(sort === key && !desc ? 'chronological' : key)
            setDesc(key !== sort || !desc)
          }}
        >
          {label}
          {sort === key && (desc ? <ArrowDown size={12} /> : <ArrowUp size={12} />)}
        </button>
      </th>
    )
  }
  function node(n: Item) {
    const Icon = nodeIcon(n.node_id)
    return (
      <span className="name-cell" title={n.node_id}>
        <Icon size={16} />
        <b>{displayName(n, t)}</b>
        {n.node_id !== displayName(n, t) && <code>{n.node_id}</code>}
      </span>
    )
  }
  return (
    <section className={'panel explore' + (profiled ? ' profile-explore' : '')} id="nodes">
      <div className="panel-head">
        <div className="table-tabs">
          <button aria-pressed={view === 'table'} onClick={() => set('table')}>
            <Table2 size={16} />
            {t('节点明细', 'Node details')}
            <span className="count">{rows.length}</span>
          </button>
          <button aria-pressed={view === 'waterfall'} onClick={() => set('waterfall')}>
            <ChartGantt size={17} />
            {t('耗时瀑布', 'Waterfall')}
          </button>
        </div>
        <div className="table-tools">
          <div className="searchbox">
            <Search size={15} />
            <input
              value={query}
              onChange={(e) => search(e.target.value)}
              placeholder={t('搜索节点', 'Search nodes')}
            />
          </div>
          <select
            className="select"
            value={filter}
            aria-label={t('筛选状态', 'Filter')}
            onChange={(e) => change(e.target.value as Filter)}
          >
            <option value="all">{t('全部状态', 'All states')}</option>
            <option value="affected">{t('非一致节点', 'All changes')}</option>
            {statuses
              .filter((s) => s !== 'unresolved' || diff.summary.unresolved)
              .map((s) => (
                <option key={s} value={s}>
                  {stateLabel(s, t)}
                </option>
              ))}
            <option value="regressions">{t('耗时回退', 'Slower')}</option>
            <option value="drifts">{t('输出漂移', 'Output drift')}</option>
          </select>
        </div>
      </div>
      {rows.length === 0 ? (
        <div className="empty">
          {t('没有匹配的节点', 'No matching nodes')}
          <button
            className="btn"
            onClick={() => {
              search('')
              change('all')
            }}
          >
            {t('清除筛选', 'Clear filters')}
          </button>
        </div>
      ) : view === 'table' ? (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>{t('节点', 'Node')}</th>
                <th>{t('状态', 'State')}</th>
                {column(t('基准耗时', 'Base'), 'base')}
                {column(t('目标耗时', 'Target'), 'target')}
                {column(t('耗时差', 'Δ time'), 'delta')}
                {column(t('变化率', 'Δ %'), 'pct')}
                {profiled && column(t('调用次数', 'Calls'), 'calls')}
                {profiled && column(t('自身耗时 (ms)', 'Self (ms)'), 'self')}
                <th>{t('变化原因', 'Findings')}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {rows.slice(0, count).map((n) => (
                <tr key={n.node_id} onClick={() => choose(n)} data-row={n.node_id}>
                  <td>
                    <button
                      onClick={(e) => {
                        e.stopPropagation()
                        choose(n)
                      }}
                    >
                      {node(n)}
                    </button>
                  </td>
                  <td>
                    <Badge state={n.status} compact />
                  </td>
                  <td>{n.base ? num(n.base.latency_ms) + ' ms' : '—'}</td>
                  <td>{n.target ? num(n.target.latency_ms) + ' ms' : '—'}</td>
                  <td className={n.latency.regressed ? 'warning-text' : ''}>
                    {n.latency.delta_ms == null ? '—' : signed(n.latency.delta_ms) + ' ms'}
                  </td>
                  <td>
                    <Delta time={n.latency} plain />
                  </td>
                  {profiled && (
                    <td>
                      {num(n.base?.profile?.calls)} → {num(n.target?.profile?.calls)}
                    </td>
                  )}
                  {profiled && (
                    <td>
                      {num(n.base?.profile?.self_ms)} → {num(n.target?.profile?.self_ms)}
                    </td>
                  )}
                  <td className="findings">
                    {n.reasons.length ? n.reasons.map((r) => reason(r, t)).join(' · ') : '—'}
                  </td>
                  <td>
                    <ChevronRight size={15} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="waterfall">
          <div className="w-info">
            <span>
              <i />
              {t('基准', 'Base')}
            </span>
            <span>
              <i />
              {t('目标', 'Target')}
            </span>
            <small>
              {profiled
                ? t(
                    '按运行起点显示每个函数前 128 段活动区间，扣除记录器计时。',
                    'First 128 active intervals per function; excludes measured recorder time.',
                  )
                : t(
                    '按运行起点对齐；嵌套与并行耗时不可相加。',
                    'Aligned at run start. Nested and parallel durations overlap.',
                  )}
            </small>
          </div>
          <div className="water-row">
            <span />
            <div className="scale">
              {[0, 1, 2, 3, 4].map((i) => (
                <span key={i}>{num((max * i) / 4)} ms</span>
              ))}
            </div>
          </div>
          {rows.slice(0, count).map((n) => (
            <button key={n.node_id} className="water-row" onClick={() => choose(n)}>
              {node(n)}
              <div className="tracks">
                {[n.base, n.target].map((r, i) => (
                  <div className="track" key={i}>
                    {r &&
                      activeIntervals(r).map(([start, duration], j) => (
                        <i
                          key={j}
                          style={{
                            left: (start / 1000 / max) * 100 + '%',
                            width: (duration / 1000 / max) * 100 + '%',
                          }}
                          title={`#${j + 1} · +${num(start / 1000)} ms · ${num(duration / 1000)} ms`}
                        />
                      ))}
                  </div>
                ))}
              </div>
            </button>
          ))}
        </div>
      )}
      {rows.length > count && (
        <button className="btn m-4" onClick={() => more(count + 100)}>
          {t('显示更多', 'Show more')}
        </button>
      )}
    </section>
  )
}

export function Trends({ diff, demo }: { diff: Report; demo: boolean }) {
  const t = useT()
  const [limit, setLimit] = useState(20)
  const [data, setData] = useState<Trend | null>(null)
  const [error, setError] = useState('')
  const a = diff.base_run,
    b = diff.target_run
  const mismatch = a.case_id !== b.case_id || a.version === b.version
  useEffect(() => {
    if (mismatch) return
    const controller = new AbortController()
    const q = new URLSearchParams({
      base: a.version,
      target: b.version,
      case: a.case_id,
      limit: String(limit),
      threshold_pct: String(diff.config.threshold_pct),
      min_delta_ms: String(diff.config.min_delta_ms),
    })
    setData(null)
    setError('')
    request<Trend>('/api/trends?' + q, controller.signal)
      .then(setData)
      .catch((e) => {
        if (!controller.signal.aborted) setError(String(e))
      })
    return () => controller.abort()
  }, [diff, limit, mismatch])
  const label = {
    incomparable: t('耗时不可比', 'Not comparable'),
    stable: t('未超阈值', 'Within limits'),
    insufficient: t('样本不足', 'Small sample'),
    regression: t('持续回退', 'Regression'),
    watch: t('需关注', 'Watch'),
    added: t('新增', 'Added'),
    removed: t('移除', 'Removed'),
  }
  const cell = (m: Metric, k: 'p50' | 'p95') => (
    <div className="stats-cell">
      {num(m.base[k])}
      <ArrowRight size={13} />
      <b>{num(m.target[k])}</b>
      <Delta time={m[k]} plain />
    </div>
  )
  return (
    <section className="trends panel">
      <header className="panel-head">
        <h2>
          <ChartNoAxesCombined size={18} />
          {t('同场景多次运行', 'Repeated runs')} <code>{a.case_id}</code>
        </h2>
        <select className="select" value={limit} onChange={(e) => setLimit(+e.target.value)}>
          {[5, 10, 20, 50, 100, 200].map((n) => (
            <option value={n} key={n}>
              {t('各取最近 ' + n + ' 次', 'Last ' + n + ' per version')}
            </option>
          ))}
        </select>
      </header>
      {mismatch ? (
        <div className="empty">
          {t('请在上方选择同一场景的两个不同版本。', 'Choose two different versions of the same case.')}
        </div>
      ) : error ? (
        <div className="empty error-text">{error}</div>
      ) : !data ? (
        <div className="empty">{t('正在计算…', 'Calculating…')}</div>
      ) : (
        <>
          {data.warnings.length > 0 && (
            <p className="notice warning">{data.warnings.map((w) => reason(w, t)).join(' ')}</p>
          )}
          <p className="trend-note">
            {demo
              ? a.case_id === 'exact-limit'
                ? t(
                    '内置跨语言订单实测，每种实现仅运行一次。',
                    'One recorded checkout per implementation. ',
                  )
                : a.case_id === 'electricity'
                  ? t(
                      '内置电费计算实测样例，每版仅运行一次。',
                      'One example measurement per billing revision. ',
                    )
                  : t('以下为内置模拟样本。', 'These are synthetic samples. ')
              : ''}
            {t(
              '按版本和场景选择最近的运行，独立于具体运行 ID。节点只统计实际执行次数。',
              'Cohorts use the latest runs by version and case, independent of selected run IDs. Only executed nodes count.',
            )}
          </p>
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>{t('节点', 'Node')}</th>
                  <th>{t('样本数', 'Samples')}</th>
                  <th>P50 (ms)</th>
                  <th>P95 (ms)</th>
                  <th>{t('失败数', 'Errors')}</th>
                  <th>{t('判定', 'Signal')}</th>
                </tr>
              </thead>
              <tbody>
                {[data.overall, ...data.nodes].map((m, i) => {
                  const row = diff.nodes.find((n) => n.node_id === m.node_id)
                  return (
                    <tr key={i}>
                      <td>
                        <b>{row ? displayName(row, t) : m.name || t('总耗时', 'Wall time')}</b>
                      </td>
                      <td>
                        {m.base.n} → {m.target.n}
                      </td>
                      <td>{cell(m, 'p50')}</td>
                      <td>{cell(m, 'p95')}</td>
                      <td>
                        {m.base.errors} → {m.target.errors}
                      </td>
                      <td>
                        <span className={'signal signal-' + m.signal}>{label[m.signal]}</span>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
          <p className="trend-note">
            {t(
              '采用最近秩分位数。任一侧不足 5 个样本则不判断；P50 与 P95 均超阈值标为回退，仅一项超标提示关注。小样本 P95 接近最大值，不代表统计显著。',
              'Nearest-rank percentiles. At least 5 observations per side. Both P50 and P95 over the threshold: regression. One: watch. Small-sample P95 approaches the maximum; this is not a significance test.',
            )}
          </p>
        </>
      )}
    </section>
  )
}
