import { version } from '../package.json'
import { lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  BookOpen,
  ChartNoAxesCombined,
  ChevronDown,
  CircleCheck,
  FileUp,
  FolderOpen,
  GitCompareArrows,
  Languages,
  LoaderCircle,
  Moon,
  RefreshCw,
  Sun,
} from 'lucide-react'
import { loadDiff, request } from './api'
import {
  ConfigModal,
  ExportMenu,
  HelpModal,
  ImportModal,
  Popover,
  PreviewBanner,
  Selectors,
  SummaryBar,
  type Filter,
} from './Controls'
import { IconButton, Locale, measurementLabel, reason, translate } from './core'
import { Explore, matches, Trends } from './Explore'
import { SourcePanel } from './Profile'
import Topology from './Topology'
import type { Config, Item, Lang, Listing, Preview, Report, Tab, WatchState } from './types'

const Details = lazy(() => import('./Drawer').then((module) => ({ default: module.Details })))

function pref(key: string, defaultValue: string) {
  try {
    return localStorage.getItem('tracediff.' + key) || defaultValue
  } catch {
    return defaultValue
  }
}
function save(key: string, val: string) {
  try {
    localStorage.setItem('tracediff.' + key, val)
  } catch {
    /* Storage is optional in private windows. */
  }
}
const standalone = import.meta.env.MODE === 'standalone'
const params = new URLSearchParams(location.search)
const localeFromURL = params.get('lang')
const example = params.get('demo')
function updateUrl(key: string, value: string) {
  if (location.protocol === 'file:') return
  const url = new URL(location.href)
  url.searchParams.set(key, value)
  history.replaceState(null, '', url)
}
const initialLang =
  localeFromURL === 'en' || localeFromURL === 'zh'
    ? localeFromURL
    : pref('lang', standalone && !navigator.language.toLowerCase().startsWith('zh') ? 'en' : 'zh')

const defaults: Config = { threshold_pct: 20, min_delta_ms: 0, ignore: [] }
const blank: Listing = { base: null, target: null, demo: false, runs: [], issues: [] }

export default function App() {
  const [lang, setLang] = useState<Lang>(initialLang === 'en' ? 'en' : 'zh')
  const [light, setLight] = useState(() => pref('theme', 'dark') === 'light')
  const t = translate(lang)
  const [page, navigate] = useState<'diff' | 'trends'>('diff')
  const [dialog, show] = useState<'rules' | 'help' | 'import' | null>(null)
  const [listing, setListing] = useState<Listing>(blank)
  const [pair, setPair] = useState<string[]>([])
  const [config, setConfig] = useState<Config>(defaults)
  const [report, setReport] = useState<Report | null>(null)
  const [preview, setPreview] = useState<Preview | null>(null)
  const [active, detail] = useState<{ id: string; tab?: Tab } | null>(null)
  const [filter, refine] = useState<Filter>('all')
  const [err, error] = useState('')
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [revision, reload] = useState(0)
  const [following, follow] = useState(true)
  const [disconnected, offline] = useState(false)
  const previous = useRef<string[]>([])
  const close = () => show(null)
  const refresh = () => reload((n) => n + 1)
  const resume = () => {
    previous.current = []
    follow(true)
    refresh()
  }
  const select = (ids: string[]) => {
    setPair(ids)
    previous.current = ids
    refine('all')
    detail(null)
  }
  const choose = (n: Item, tab?: Tab) => detail({ id: n.node_id, tab })

  useEffect(() => {
    const el = document.documentElement
    el.lang = lang === 'zh' ? 'zh-CN' : 'en'
    el.dataset.theme = light ? 'light' : 'dark'
    save('lang', lang)
    save('theme', el.dataset.theme)
  }, [lang, light])
  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    error('')
    request<Listing>('/api/runs', controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return
        setListing(data)
        const existing = previous.current
        const valid =
          !data.watch &&
          existing.length === 2 &&
          existing.every((id) => data.runs.some((m) => m.run_id === id))
        const chosen =
          data.demo && scenarios.find((o) => o.key === (example || (standalone ? 'compute' : 'gateway')))
        const first = chosen ? chosen.pair : data.target ? [data.base || data.target, data.target] : []
        const ids = valid ? [...existing] : first
        if (data.watch && existing.length && data.target) {
          // Preserve the selected function and filter while stepping through saves.
          setPair(ids)
          previous.current = ids
        } else select(ids)
        if (!data.target) setReport(null)
      })
      .catch((e) => {
        if (!controller.signal.aborted) error(String(e))
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => controller.abort()
  }, [revision])

  const watch = listing.watch
  useEffect(() => {
    if (!watch || preview || !following) return
    const controller = new AbortController()
    let timer: number
    async function poll() {
      try {
        const { watch: next } = await request<{ watch: WatchState | null }>(
          '/api/health',
          controller.signal,
        )
        if (controller.signal.aborted) return
        if (!next) throw Error()
        offline(false)
        if (next.revision !== watch?.revision || next.case_id !== watch.case_id) {
          refresh()
          return
        }
        if (next.busy !== watch.busy) setListing((list) => ({ ...list, watch: next }))
      } catch {
        if (!controller.signal.aborted) offline(true)
      }
      if (!controller.signal.aborted) timer = window.setTimeout(poll, 900)
    }
    timer = window.setTimeout(poll, 700)
    return () => {
      controller.abort()
      clearTimeout(timer)
    }
  }, [watch, preview, following])

  useEffect(() => {
    if (!preview && pair.length !== 2) return
    const controller = new AbortController()
    error('')
    setBusy(true)
    loadDiff(pair, config, preview, controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return
        setReport(data)
      })
      .catch((e) => {
        if (!controller.signal.aborted) {
          error(String(e))
          setReport(null)
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setBusy(false)
      })
    return () => controller.abort()
  }, [pair, config, preview])

  const current = report?.nodes.find((n) => n.node_id === active?.id)
  const focus = useMemo(
    () =>
      filter === 'all'
        ? null
        : new Set(report?.nodes.filter((n) => matches(n, filter)).map((n) => n.node_id)),
    [filter, report],
  )
  const imported = !!preview
  const demo = listing.demo && !preview
  const swap = () => {
    if (preview) setPreview({ base: preview.target, target: preview.base })
    else {
      if (watch) follow(false)
      select([pair[1], pair[0]])
    }
  }
  const scenarios = [
    {
      key: 'gateway',
      pair: ['demo-v1', 'demo-v2'],
      label: t('网关升级', 'Gateway upgrade'),
      note: t('新增网关、路由变慢与输出漂移', 'New gateway, slower routing and output drift'),
    },
    {
      key: 'compute',
      pair: ['energy-v1', 'energy-v2'],
      label: t('电费计算', 'Electricity bill'),
      note: t(
        '改计费公式，查看代码行、耗时和账单差额',
        'Source edits, line timings and billing changes',
      ),
    },
    {
      key: 'cart',
      pair: ['cart-node', 'cart-go'],
      label: t('跨语言订单', 'Cross-language checkout'),
      note: t('Node.js → Go，定位多收的 6 元运费', 'Node.js → Go: trace a ¥6 shipping error'),
    },
    {
      key: '429',
      pair: ['demo-v1', 'demo-429'],
      label: t('429 降级', '429 fallback'),
      note: t('异常栈、跳过节点及降级路径', 'Exception, skipped steps and fallback'),
    },
  ]
  const scenario = scenarios.find((o) => o.pair[0] === pair[0] && o.pair[1] === pair[1])
  const title = demo
    ? pair[1]?.startsWith('energy-')
      ? t('电费计算系统', 'Electricity billing')
      : pair[1]?.startsWith('cart-')
        ? t('跨语言订单计算', 'Cross-language checkout')
        : t('多模型 API 网关', 'Multi-model API gateway')
    : report?.target_run.case_id || t('本地运行对比', 'Local traces')
  const firstRun = !demo && !imported && pair.length === 2 && pair[0] === pair[1]

  return (
    <Locale.Provider value={lang}>
      <div className="topbar">
        <header className="shell header-inner">
          <div className="brand">
            <img src="/mark.svg" width="30" height="30" alt="" />
            TraceDiff
          </div>
          <nav>
            <button aria-pressed={page === 'diff'} onClick={() => navigate('diff')}>
              <GitCompareArrows size={17} />
              {t('版本对比', 'Compare')}
            </button>
            <button
              aria-pressed={page === 'trends'}
              disabled={
                !report ||
                imported ||
                report.base_run.origin === 'otlp' ||
                report.target_run.origin === 'otlp'
              }
              title={
                report?.base_run.origin === 'otlp' || report?.target_run.origin === 'otlp'
                  ? t('导入的是一对调用链，不能作为重复测量。', 'A pair of OTLP traces is not a cohort.')
                  : undefined
              }
              onClick={() => navigate('trends')}
            >
              <ChartNoAxesCombined size={17} />
              {t('趋势分析', 'Trends')}
            </button>
          </nav>
          <div className="header-right">
            <span className="local">
              <i />
              {standalone ? t('浏览器本地计算', 'In-browser only') : t('本地运行', 'Local only')}
            </span>
            <button
              className="help"
              onClick={() => show('help')}
              aria-label={t('接入指南', 'Quickstart')}
            >
              <BookOpen size={16} />
              <span>{t('接入指南', 'Quickstart')}</span>
            </button>
            <IconButton
              label={t('English', '简体中文')}
              onClick={() => {
                const next = lang === 'zh' ? 'en' : 'zh'
                setLang(next)
                if (localeFromURL) updateUrl('lang', next)
              }}
            >
              <Languages size={17} />
            </IconButton>
            <IconButton
              label={light ? t('深色模式', 'Dark mode') : t('浅色模式', 'Light mode')}
              onClick={() => setLight(!light)}
            >
              {light ? <Moon size={17} /> : <Sun size={17} />}
            </IconButton>
          </div>
        </header>
      </div>
      <main className="shell workspace" aria-busy={busy || loading}>
        <div className="title-row">
          <div className="title-cluster">
            <h1 title={title}>{title}</h1>
            {demo && (
              <Popover
                className="demo-menu"
                render={(toggle, open) => (
                  <button onClick={toggle} className="scenario" aria-expanded={open}>
                    <span>DEMO</span> {scenario?.label || t('自由对比', 'Custom pair')}
                    <ChevronDown size={13} />
                  </button>
                )}
              >
                {(closeMenu) => (
                  <>
                    {scenarios.map((option) => (
                      <button
                        key={option.key}
                        data-demo={option.key}
                        onClick={() => {
                          select(option.pair)
                          updateUrl('demo', option.key)
                          navigate('diff')
                          closeMenu()
                        }}
                      >
                        <span>
                          {option.label}
                          <small>{option.note}</small>
                        </span>
                        {scenario === option && <CircleCheck size={16} />}
                      </button>
                    ))}
                  </>
                )}
              </Popover>
            )}
            {busy && <LoaderCircle size={16} className="animate-spin subtle" />}
          </div>
          <div className="main-actions">
            <button className="btn" onClick={() => show('import')}>
              <FileUp size={16} />
              {t('导入 JSONL', 'Open JSONL')}
            </button>
            {report && page === 'diff' && <ExportMenu report={report} />}
          </div>
        </div>
        {!!watch && !imported && (
          <div
            className={'notice run-status ' + (disconnected || watch.exit_code ? 'warning' : '')}
            role="status"
          >
            <span className="live-dot">
              {!following
                ? t('浏览历史', 'Browsing history')
                : disconnected
                  ? t('连接已断开', 'Disconnected')
                  : watch.busy
                    ? t('正在运行…', 'Running…')
                    : t('保存后自动重跑', 'Rerun on save')}{' '}
              · #{watch.revision}
            </span>
            {following && !disconnected && !watch.busy && !!watch.exit_code && (
              <span>
                {t(
                  '运行异常，请查看终端。下方仅显示已生成的记录。',
                  'Run failed. See the terminal. Only completed traces are shown.',
                )}
              </span>
            )}
            {following && firstRun && !watch.exit_code && !watch.busy && (
              <span>
                {t(
                  '已记录基准。修改并保存项目代码后，将自动与本次对比。',
                  'Baseline recorded. Save a code change to compare against this run.',
                )}
              </span>
            )}
            <button
              className="btn small-btn ml-auto"
              onClick={() => (following && !disconnected ? follow(false) : resume())}
            >
              {following && !disconnected
                ? t('暂停跟随', 'Pause updates')
                : t('跟随最新', 'Follow latest')}
            </button>
          </div>
        )}
        {firstRun && !watch && (
          <p className="notice">
            {t(
              '两侧是同一次运行。选择不同版本或再次运行脚本，再刷新。',
              'Both sides show one run. Choose a different run, or run the script again and refresh.',
            )}
          </p>
        )}
        {imported && (
          <PreviewBanner
            close={() => {
              setPreview(null)
              setReport(null)
              detail(null)
              refine('all')
              refresh()
            }}
          />
        )}
        {(pair.length === 2 || imported) && (
          <Selectors
            pair={pair}
            list={listing}
            report={report}
            config={config}
            preview={imported}
            select={(i, id) => {
              if (watch) follow(false)
              select(pair.map((p, j) => (i === j ? id : p)))
            }}
            swap={swap}
            busy={loading || busy}
            settings={() => show('rules')}
            refresh={demo ? refresh : resume}
          />
        )}
        {listing.issues.length > 0 && !preview && (
          <details className="notice warning">
            <summary>
              {listing.issues.length} {t('条记录无法索引，点击查看', 'index issues — see details')}
            </summary>
            {listing.issues.slice(0, 20).map((i, k) => (
              <div key={k}>
                {i.file || i.id}: {i.code}
              </div>
            ))}
          </details>
        )}
        {err && (
          <div className="notice warning" role="alert">
            <AlertTriangle size={16} />
            {err}
            <button className="btn ml-auto" onClick={refresh}>
              {t('重试', 'Retry')}
            </button>
          </div>
        )}
        {report && !err ? (
          <>
            {page === 'diff' && report.target_run.measurement?.collector.startsWith('exec') && (
              <p className="notice command-note">
                {demo && scenario?.key === 'cart'
                  ? t(
                      '同一笔 100 元订单，Go 版多收了 6 元。点「运费计算」查看差异。总耗时包含进程启动，极短步骤可能显示为 0，单次运行不能代表语言性能。',
                      'The Go version charges ¥6 extra on a ¥100 order. Open Shipping to see why. Totals include startup. Short steps may round to zero. This is not a language benchmark.',
                    )
                  : t(
                      '总耗时包含进程启动和等待。请确认两次运行使用了可比的输入和环境。',
                      'Wall time includes process startup and waits. Verify the workloads and runtime environments before comparing speed.',
                    )}
              </p>
            )}
            {page === 'diff' && report.warnings.length > 0 && (
              <div className="notice warning">
                <AlertTriangle size={16} />
                <span>
                  {report.warnings.map((w) => reason(w, t)).join(' ')}
                  {report.timing_check.status === 'incomparable' &&
                    (report.base_run.measurement || report.target_run.measurement) &&
                    report.timing_check.differences.join() !== 'case_id' && (
                      <code className="capture-pair">
                        {measurementLabel(report.base_run, t)} → {measurementLabel(report.target_run, t)}
                      </code>
                    )}
                </span>
              </div>
            )}
            {page === 'diff' ? (
              <>
                <SummaryBar diff={report} filter={filter} setFilter={refine} />
                <SourcePanel diff={report} choose={choose} key={report.target_run.run_id} />
                <Topology diff={report} choose={choose} focus={focus} light={light} />
                <Explore diff={report} filter={filter} change={refine} choose={choose} />
              </>
            ) : (
              <Trends diff={report} demo={demo} />
            )}
          </>
        ) : (
          !err &&
          (busy || loading ? (
            <div className="empty">
              <LoaderCircle size={22} className="animate-spin" />
              {t('读取运行记录…', 'Loading runs…')}
            </div>
          ) : (
            <div className="empty first-run panel">
              <FolderOpen size={38} />
              <h2>{t('还没有可用的运行记录', 'No completed runs yet')}</h2>
              <p>
                {t(
                  '用 exec 运行任意本地命令，或用 watch 跟踪 Python 脚本。也可以直接导入两份 JSONL。',
                  'Run a local command with exec, profile Python with watch, or open two JSONL files.',
                )}
              </p>
              <code>python3 -m tracediff exec -- node app.js</code>
              <div className="flex items-center gap-3">
                <button className="btn" onClick={refresh}>
                  <RefreshCw size={15} />
                  {t('刷新', 'Refresh')}
                </button>
                <button className="btn primary" onClick={() => show('help')}>
                  {t('接入指南', 'Quickstart')}
                </button>
              </div>
            </div>
          ))
        )}
        <footer>
          TraceDiff <span>·</span>{' '}
          {t('仅在本机处理 · 不上传运行数据', 'Local processing · no telemetry')}
          <a
            className="ml-auto"
            href="https://github.com/windsup516/TraceDiff"
            target="_blank"
            rel="noreferrer"
          >
            GitHub · v{version}
          </a>
        </footer>
      </main>

      {dialog === 'help' && <HelpModal close={close} />}
      {dialog === 'rules' && <ConfigModal config={config} apply={setConfig} close={close} />}
      {dialog === 'import' && (
        <ImportModal
          close={close}
          submit={async (files) => {
            const data = await loadDiff([], config, files)
            setReport(data)
            setPreview(files)
            detail(null)
            refine('all')
            navigate('diff')
            close()
          }}
        />
      )}
      {current && report && (
        <Suspense fallback={null}>
          <Details
            key={current.node_id}
            diff={report}
            item={current}
            initial={active?.tab}
            close={() => detail(null)}
            select={choose}
            ignore={(p) => setConfig((c) => ({ ...c, ignore: [...new Set([...c.ignore, p])] }))}
          />
        </Suspense>
      )}
    </Locale.Provider>
  )
}
