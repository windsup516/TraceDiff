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
import { IconButton, Locale, reason, translate } from './core'
import { Explore, matches, Trends } from './Explore'
import Topology from './Topology'
import type { Config, Item, Lang, Listing, Preview, Report, Tab } from './types'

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
const defaults: Config = { threshold_pct: 20, min_delta_ms: 0, ignore: [] }
const blank: Listing = { base: null, target: null, demo: false, runs: [], issues: [] }

export default function App() {
  const [lang, setLang] = useState<Lang>(() => (pref('lang', 'zh') === 'en' ? 'en' : 'zh'))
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
  const previous = useRef<string[]>([])
  const close = () => show(null)
  const refresh = () => reload((n) => n + 1)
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
          existing.length === 2 && existing.every((id) => data.runs.some((m) => m.run_id === id))
        select(valid ? [...existing] : data.target ? [data.base || data.target, data.target] : [])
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
    else select([pair[1], pair[0]])
  }
  const title = demo
    ? t('多模型 API 网关', 'Multi-model API gateway')
    : report?.target_run.case_id || t('本地运行对比', 'Local traces')
  const normal = pair[0] === 'demo-v1' && pair[1] === 'demo-v2'
  const fallback = pair[0] === 'demo-v1' && pair[1] === 'demo-429'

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
              disabled={!report || imported}
              onClick={() => navigate('trends')}
            >
              <ChartNoAxesCombined size={17} />
              {t('趋势分析', 'Trends')}
            </button>
          </nav>
          <div className="header-right">
            <span className="local">
              <i />
              {t('本地运行', 'Local only')}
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
              onClick={() => setLang(lang === 'zh' ? 'en' : 'zh')}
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
                    <span>DEMO</span>{' '}
                    {normal
                      ? t('网关升级', 'Gateway upgrade')
                      : fallback
                        ? t('429 降级', '429 fallback')
                        : t('自由对比', 'Custom pair')}
                    <ChevronDown size={13} />
                  </button>
                )}
              >
                {(closeMenu) => (
                  <>
                    {['demo-v2', 'demo-429'].map((id, i) => (
                      <button
                        key={id}
                        onClick={() => {
                          select(['demo-v1', id])
                          navigate('diff')
                          closeMenu()
                        }}
                      >
                        <span>
                          {i ? t('429 降级', '429 fallback') : t('网关升级', 'Gateway upgrade')}
                          <small>
                            {i
                              ? t('异常栈、跳过节点及降级路径', 'Exception, skipped steps and fallback')
                              : t(
                                  '新增网关、路由回退与输出漂移',
                                  'New gateway, slower routing and output drift',
                                )}
                          </small>
                        </span>
                        {(i ? fallback : normal) && <CircleCheck size={16} />}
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
            select={(i, id) => select(pair.map((p, j) => (i === j ? id : p)))}
            swap={swap}
            busy={loading || busy}
            settings={() => show('rules')}
            refresh={refresh}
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
            {report.warnings.length > 0 && (
              <div className="notice warning">
                <AlertTriangle size={16} />
                <span>{report.warnings.map((w) => reason(w, t)).join(' ')}</span>
              </div>
            )}
            {page === 'diff' ? (
              <>
                <SummaryBar diff={report} filter={filter} setFilter={refine} />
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
                  '使用 Python SDK 采集一次请求，或导入两份 JSONL 即可开始对比。',
                  'Trace a Python request or open two JSONL files to get started.',
                )}
              </p>
              <code>python3 -m tracediff demo</code>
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
          <span className="ml-auto">v0.1.0</span>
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
