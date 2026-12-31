import { version } from '../package.json'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import {
  AlertTriangle,
  ArrowLeftRight,
  ArrowRight,
  BookOpen,
  Check,
  ChevronDown,
  Clock3,
  CodeXml,
  Download,
  FileJson,
  FileText,
  FileUp,
  GitBranch,
  Play,
  RefreshCw,
  Search,
  SlidersHorizontal,
  X,
} from 'lucide-react'
import {
  clipId,
  CopyButton,
  dateLabel,
  Delta,
  IconButton,
  measurementLabel,
  Modal,
  num,
  useT,
} from './core'
import type { Config, Listing, Meta, Preview, Report, Side, T, Status } from './types'
import { download, markdown } from './api'

export function Popover({
  render,
  children,
  className = '',
}: {
  render: (toggle: () => void, open: boolean) => ReactNode
  children: (close: () => void) => ReactNode
  className?: string
}) {
  const [open, set] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const outside = (e: Event) => {
      if (!root.current?.contains(e.target as Node)) set(false)
    }
    const esc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') set(false)
    }
    window.addEventListener('pointerdown', outside)
    window.addEventListener('focusin', outside)
    window.addEventListener('keydown', esc)
    return () => {
      window.removeEventListener('pointerdown', outside)
      window.removeEventListener('focusin', outside)
      window.removeEventListener('keydown', esc)
    }
  }, [open])
  return (
    <div ref={root} className={'popover ' + className}>
      {render(() => set(!open), open)}
      {open && <div className="popup">{children(() => set(false))}</div>}
    </div>
  )
}

function RunMenu({
  list,
  selected,
  onSelect,
  close,
}: {
  list: Listing
  selected: Meta | undefined
  onSelect: (id: string) => void
  close: () => void
}) {
  const t = useT()
  const [query, set] = useState('')
  const options = useMemo(
    () =>
      list.runs.filter((m) =>
        [m.version, m.run_id, m.case_id, m.label ?? '']
          .join(' ')
          .toLowerCase()
          .includes(query.trim().toLowerCase()),
      ),
    [query, list],
  )
  const pick = (m: Meta) => {
    onSelect(m.run_id)
    close()
  }
  return (
    <>
      <div className="searchbox">
        <Search size={15} />
        <input
          autoFocus
          value={query}
          onChange={(e) => set(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && options[0]) pick(options[0])
          }}
          placeholder={t('搜索版本、运行 ID 或场景', 'Find a version, ID or case')}
        />
      </div>
      <div className="runs">
        {options.slice(0, 200).map((m) => (
          <button
            key={m.run_id}
            title={m.run_id}
            className={selected?.run_id === m.run_id ? 'selected' : ''}
            onClick={() => pick(m)}
          >
            <div className="flex-1 min-w-0">
              <div className="flex items-center gap-2 truncate">
                <b>{m.version}</b>
                <code>{clipId(m.run_id)}</code>
                {m.status === 'error' && <AlertTriangle className="error-text" size={13} />}
              </div>
              <div className="muted truncate">
                {m.case_id} · {dateLabel(m.started_at)} · {num(m.duration_ms)} ms
              </div>
            </div>
            {selected?.run_id === m.run_id && <Check size={16} />}
          </button>
        ))}
        {options.length === 0 && (
          <div className="subtle p-3">{t('没有匹配的运行', 'No matching runs')}</div>
        )}
        {options.length > 200 && (
          <div className="subtle p-3">{t('请搜索以缩小范围', 'Search to narrow results')}</div>
        )}
      </div>
    </>
  )
}
function Picker({
  side,
  value,
  list,
  onSelect,
  preview,
}: {
  side: Side
  value?: Meta
  list: Listing
  onSelect: (id: string) => void
  preview: boolean
}) {
  const t = useT()
  const label = side === 'base' ? t('基准版本', 'Base') : t('目标版本', 'Target')
  return (
    <Popover
      className={'picker ' + side}
      render={(toggle, open) => (
        <button
          disabled={preview}
          aria-label={label}
          aria-expanded={open}
          className="pick-value"
          onClick={toggle}
        >
          <GitBranch size={16} />
          <span className="pick-label">{label}</span>
          <strong className="truncate">{value?.version || '—'}</strong>
          {value && value.run_id !== value.version && (
            <code className="truncate" title={value.run_id}>
              {clipId(value.run_id)}
            </code>
          )}
          {!preview && <ChevronDown className="ml-auto" size={16} />}
        </button>
      )}
    >
      {(close) => <RunMenu selected={value} list={list} close={close} onSelect={onSelect} />}
    </Popover>
  )
}
interface SelectorProps {
  pair: string[]
  list: Listing
  report: Report | null
  config: Config
  preview: boolean
  busy: boolean
  select: (index: number, id: string) => void
  swap: () => void
  settings: () => void
  refresh: () => void
}
export function Selectors({
  pair,
  list,
  report,
  config,
  preview,
  select,
  swap,
  settings,
  refresh,
  busy,
}: SelectorProps) {
  const t = useT()
  const get = (i: number) =>
    preview ? report?.[i === 0 ? 'base_run' : 'target_run'] : list.runs.find((m) => m.run_id === pair[i])
  return (
    <div className="selectors">
      <Picker
        side="base"
        value={get(0)}
        list={list}
        onSelect={(id) => select(0, id)}
        preview={preview}
      />
      <IconButton label={t('交换对比方向', 'Swap runs')} onClick={swap} extra="swap">
        <ArrowLeftRight size={17} />
      </IconButton>
      <Picker
        side="target"
        value={get(1)}
        list={list}
        onSelect={(id) => select(1, id)}
        preview={preview}
      />
      <div className="selector-tools">
        <button className="btn rules" onClick={settings}>
          <SlidersHorizontal size={16} />
          {t('耗时阈值', 'Threshold')}
          <b>&gt; {config.threshold_pct}%</b>
          {config.min_delta_ms > 0 && <b>+{num(config.min_delta_ms)}ms</b>}
          {config.ignore.length > 0 && <span className="count">{config.ignore.length}</span>}
        </button>
        {!preview && (
          <IconButton
            label={t('重新读取本地记录', 'Reload local traces')}
            onClick={refresh}
            extra="boxed"
          >
            <RefreshCw size={16} className={busy ? 'animate-spin' : ''} />
          </IconButton>
        )}
      </div>
    </div>
  )
}

export function ConfigModal({
  config,
  apply,
  close,
}: {
  config: Config
  apply: (v: Config) => void
  close: () => void
}) {
  const t = useT()
  const [threshold, setThreshold] = useState(String(config.threshold_pct))
  const [floor, setFloor] = useState(String(config.min_delta_ms))
  const [lines, setLines] = useState(config.ignore.join('\n'))
  const paths = [
    ...new Set(
      lines
        .split('\n')
        .map((p) => p.trim())
        .filter(Boolean),
    ),
  ]
  const invalid =
    paths.length > 100 ||
    paths.some((p) => p.length > 1024 || !/^\/(input|output)(\/([^~]|~[01])*)?$/.test(p))
  return (
    <Modal title={t('对比规则', 'Comparison rules')} onClose={close}>
      <form
        className="dialog-body stack"
        onSubmit={(e) => {
          e.preventDefault()
          if (!invalid) {
            apply({ threshold_pct: +threshold, min_delta_ms: +floor, ignore: paths })
            close()
          }
        }}
      >
        <div className="form-grid">
          <label>
            {t('耗时涨幅 (%)', 'Increase (%)')}
            <input
              required
              type="number"
              min={0}
              max={1e9}
              step="any"
              value={threshold}
              onChange={(e) => setThreshold(e.target.value)}
            />
          </label>
          <label>
            {t('最小增加量 (ms)', 'Minimum delta (ms)')}
            <input
              required
              type="number"
              min={0}
              max={1e9}
              step="0.001"
              value={floor}
              onChange={(e) => setFloor(e.target.value)}
            />
          </label>
        </div>
        <p>
          {t(
            '仅当两项都严格超过设定值才标为回退。用最小增加量过滤亚毫秒抖动。',
            'Both bounds must be exceeded. A minimum delta filters out sub-millisecond noise.',
          )}
        </p>
        <label>
          {t('忽略的 IO 路径，每行一条', 'Ignore I/O paths, one per line')}
          <textarea
            rows={5}
            value={lines}
            placeholder={'/input/request_id\n/output/items/*/timestamp'}
            onChange={(e) => setLines(e.target.value)}
          />
        </label>
        <p>
          {t(
            '使用 JSON Pointer；* 匹配一级。仅影响对比，不会删除或脱敏原始数据。',
            'Use JSON Pointer; * matches one level. This affects comparisons, not raw data or redaction.',
          )}
        </p>
        {invalid && (
          <div className="error-text">
            {t(
              '请检查路径，以 /input 或 /output 开始，最多 100 条。',
              'Check paths: start with /input or /output, up to 100.',
            )}
          </div>
        )}
        <div className="flex items-center justify-between">
          <button
            type="button"
            className="btn quiet"
            onClick={() => {
              setFloor('0')
              setThreshold('20')
              setLines('')
            }}
          >
            {t('恢复默认', 'Reset')}
          </button>
          <button type="submit" className="btn primary" disabled={invalid}>
            {t('应用规则', 'Apply rules')}
          </button>
        </div>
      </form>
    </Modal>
  )
}

export type Filter = 'all' | 'regressions' | 'drifts' | 'affected' | Status
export function SummaryBar({
  diff,
  filter,
  setFilter,
}: {
  diff: Report
  filter: Filter
  setFilter: (f: Filter) => void
}) {
  const t = useT()
  const s = diff.summary
  const states: Status[] = ['changed', 'added', 'removed', 'error', 'unchanged']
  if (s.unresolved) states.push('unresolved')
  return (
    <div className={s.unresolved ? 'summary panel with-unresolved' : 'summary panel'}>
      <div
        className="wall-time"
        title={
          diff.timing_check.status === 'unverified'
            ? t(
                '被测程序的运行环境未核实，仍按设定阈值比较。',
                'Target runtime unverified. Applying configured thresholds.',
              )
            : measurementLabel(diff.base_run, t) + ' → ' + measurementLabel(diff.target_run, t)
        }
      >
        <span className="metric-label">
          <Clock3 size={15} />
          {t('总耗时', 'Wall time')}
        </span>
        <div className="wall-value">
          <span>{num(s.total_base_ms)}</span>
          <ArrowRight size={19} />
          <strong>{num(s.total_target_ms)}</strong>
          <small>ms</small>
          <Delta time={s} />
        </div>
      </div>
      {states.map((state) => {
        const labels = {
          unchanged: t('一致', 'Unchanged'),
          unresolved: t('待核对', 'Unresolved'),
          changed: t('变更', 'Changed'),
          added: t('新增', 'Added'),
          removed: t('移除', 'Removed'),
          error: t('报错', 'Errors'),
        }
        return (
          <button
            key={state}
            className={`count-cell tone-${state} ${filter === state ? 'selected' : ''}`}
            onClick={() => setFilter(filter === state ? 'all' : state)}
            aria-pressed={filter === state}
            title={t('筛选此状态的节点', 'Filter by this status')}
          >
            <span className="metric-label">
              <i />
              {labels[state]}
            </span>
            <strong>{s[state]}</strong>
          </button>
        )
      })}
    </div>
  )
}

export function ExportMenu({ report }: { report: Report }) {
  const t = useT()
  return (
    <Popover
      className="export"
      render={(toggle, open) => (
        <button className="btn primary" aria-expanded={open} onClick={toggle}>
          <Download size={16} />
          {t('导出报告', 'Export')}
          <ChevronDown size={14} />
        </button>
      )}
    >
      {(close) => (
        <>
          <button
            className="export-choice"
            onClick={() => {
              download('tracediff.md', markdown(report), 'text/markdown')
              close()
            }}
          >
            <FileText size={17} />
            <div>
              Markdown<small>{t('仅摘要、节点 ID 和指标', 'Summary, node IDs and metrics')}</small>
            </div>
          </button>
          <button
            className="export-choice"
            onClick={() => {
              download('tracediff.json', JSON.stringify(report, null, 2), 'application/json')
              close()
            }}
          >
            <FileJson size={17} />
            <div>
              JSON
              <small>
                {t(
                  '可能含 IO、源码和错误栈，请先检查',
                  'May include I/O, source and errors. Review first.',
                )}
              </small>
            </div>
          </button>
        </>
      )}
    </Popover>
  )
}

export function ImportModal({
  close,
  submit,
}: {
  close: () => void
  submit: (v: Preview) => Promise<void>
}) {
  const t = useT()
  const [a, setA] = useState<File | null>(null)
  const [b, setB] = useState<File | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function load() {
    if (!a || !b) return
    setBusy(true)
    try {
      if (a.size + b.size > 16 * 1024 * 1024)
        throw new Error(t('文件过大，请使用 serve 命令。', 'Files too large. Use the serve command.'))
      await submit({ base: await a.text(), target: await b.text() })
    } catch (e) {
      setError(String(e))
      setBusy(false)
    }
  }
  return (
    <Modal title={t('导入两份 JSONL', 'Open two JSONL files')} onClose={close}>
      <div className="dialog-body stack">
        <p>
          {t(
            '选择两份 TraceDiff JSONL 记录。只在当前设备上对比，不上传到云端，也不留存文件。',
            'Choose two complete TraceDiff JSONL files. Compared in memory on this device, never uploaded to a cloud service or saved.',
          )}
        </p>
        <div className="form-grid">
          {(['base', 'target'] as const).map((side, i) => {
            const file = i ? b : a,
              set = i ? setB : setA
            return (
              <label
                className="dropzone"
                key={side}
                onDrop={(e) => {
                  e.preventDefault()
                  set(e.dataTransfer.files[0])
                }}
                onDragOver={(e) => e.preventDefault()}
              >
                <FileUp size={23} />
                <strong>{i ? t('目标版本', 'Target') : t('基准版本', 'Base')}</strong>
                <small>{file?.name || t('点击选择或拖入文件', 'Browse or drop file')}</small>
                <input
                  type="file"
                  accept=".jsonl,.ndjson"
                  aria-label={side}
                  onChange={(e) => set(e.target.files?.[0] || null)}
                />
              </label>
            )
          })}
        </div>
        {error && <div className="error-text break-all">{error}</div>}
        <div className="flex justify-end">
          <button disabled={busy || !a || !b} className="btn primary" onClick={load}>
            <Play size={14} />
            {t('开始对比', 'Compare files')}
          </button>
        </div>
      </div>
    </Modal>
  )
}
function snippet(t: T) {
  return (
    t('# 在应用的 Python 环境中安装本地项目', '# Install from the local project') +
    '\npython3 -m pip install .\n\n' +
    t('# 保存以下代码为 example.py', '# Save this as example.py') +
    `
from tracediff import trace_run, trace_node

@trace_node("Normalize", node_id="normalize")
def normalize(text, *, trim):
    return text.strip() if trim else text

for v in ("v1", "v2"):
    with trace_run(v, case_id="message"):
        normalize(" Hello ", trim=(v=="v2"))`
  )
}
export function HelpModal({ close }: { close: () => void }) {
  const t = useT()
  const sample = snippet(t)
  const offline = import.meta.env.MODE === 'standalone'
  const localBuild = version.includes('+')
  const launcher = offline ? `python3 TraceDiff-${version}.pyz` : 'python3 -m tracediff'
  const watch = `${launcher} watch main.py`
  const command = `${launcher} exec -- node app.js`
  return (
    <Modal title={t('接入自己的项目', 'Connect your project')} onClose={close} wide>
      <div className="dialog-body stack">
        <h3>
          <CodeXml size={17} />
          {t('普通 Python 项目 · 无需改代码', 'Plain Python project · no code changes')}
        </h3>
        <p>
          {offline && localBuild ? (
            t(
              '将配套的开发版 .pyz 文件放到项目目录，用 Python 3.10+ 运行。',
              'Place the matching development .pyz file in your project and run it with Python 3.10+.',
            )
          ) : offline ? (
            <>
              <a
                href={`https://github.com/windsup516/TraceDiff/releases/download/v${version}/TraceDiff-${version}.pyz`}
                target="_blank"
                rel="noreferrer"
              >
                {t('下载单文件分析器', 'Download the portable profiler')}
              </a>
              {t(
                '，放到项目目录，用项目的 Python 3.10+ 运行：',
                ' into your project folder. Run with the project’s Python 3.10+:',
              )}
            </>
          ) : (
            t(
              '在仓库根目录运行，或先安装 TraceDiff。',
              'Run from the repository or install TraceDiff first.',
            )
          )}{' '}
          {t(
            '把 main.py 换成脚本路径。每次保存都会实际重跑脚本，请选择可以反复执行的测试入口。',
            'Replace main.py with a trusted, repeatable script. Every save executes it again.',
          )}
        </p>
        <div className="sample">
          <CopyButton value={watch} />
          <pre>{watch}</pre>
        </div>
        <p>
          {t(
            '首次运行记录基准。默认不存源码和参数；在脚本名前加 --source 或 --io 可记录源码片段或输入输出样本（每个函数默认前 8 次）。不想自动重跑就把 watch 改成 run。',
            'The first run is the baseline. Add --source or --io before the script to include source snippets or I/O samples (first 8 calls per function by default). Use run instead of watch for one execution.',
          )}
        </p>
        <p>
          {t(
            '默认记录函数耗时。Python 3.12+ 可加 --hits 检查修改行是否执行；需要逐行计时再用 --lines，开销更高。两次采集请保持相同选项。',
            'Function timing is the default. On Python 3.12+, add --hits for line presence or --lines for higher-cost line timing. Use the same options for both runs.',
          )}
        </p>
        <h3>
          <CodeXml size={17} />
          {t('任意语言 · 直接运行命令', 'Any language · run your command')}
        </h3>
        <p>
          {t(
            `把 node app.js 换成自己的启动命令，例如 java Main 或 ./solver。修改前后各运行一次，再用 ${launcher} 打开对比。`,
            `Replace node app.js with java Main, ./solver or your own command. Run before and after the edit, then open the comparison with ${launcher}.`,
          )}
        </p>
        <div className="sample">
          <CopyButton value={command} />
          <pre>{command}</pre>
        </div>
        <p>
          {t(
            '默认只测整个进程。要对比输出，在 -- 前加 --stdout json 或 --stdout text。要看内部步骤，使用 --steps 上报计时，或用 otel 对比已有的两份 OTLP/JSON。',
            'The default measures the whole process. Add --stdout json or --stdout text before -- to compare output. For internal timings, emit events with --steps or compare two OTLP/JSON exports with otel.',
          )}
        </p>
        <details>
          <summary>
            {t('需要自定义节点？展开 Python SDK 与 CI 示例', 'Custom nodes? Python SDK and CI examples')}
          </summary>
          <div className="stack mt-4">
            <h3>
              <CodeXml size={17} />
              {t('1. 采集两个版本', '1. Capture two versions')}
            </h3>
            <p>
              {t(
                '从仓库根目录安装，或直接在根目录运行 Python 示例。跨版本保持 node_id 稳定，每次运行内唯一。',
                'Install from the repository root, or run the Python example there. Keep each node_id stable across versions, unique within a run.',
              )}
            </p>
            <div className="sample">
              <CopyButton value={sample.split('\n').slice(4).join('\n')} />
              <pre>{sample}</pre>
            </div>
            <h3>
              <BookOpen size={17} />
              {t('2. 在运行示例的目录启动', '2. In the same working directory')}
            </h3>
            <div className="sample">
              <pre>python3 example.py{'\n'}python3 -m tracediff serve --port 8766</pre>
            </div>
            <p>
              {t(
                '记录保存在 .tracediff/traces/。也可直接导入两份 JSONL。敏感业务建议设 TRACEDIFF_CAPTURE=metadata，跳过 IO、标签和异常正文。',
                'Files live in .tracediff/traces/. Or import two JSONL files. For sensitive workloads use TRACEDIFF_CAPTURE=metadata to omit I/O, tags and error text.',
              )}
            </p>
            <h3>
              <AlertTriangle size={17} />
              {t('3. 把回退检查接进 CI', '3. Fail a CI check')}
            </h3>
            <div className="sample">
              <pre>
                python3 -m tracediff diff base.jsonl target.jsonl{' \\\n'} --fail-on error,latency,output
                --min-delta-ms 2
              </pre>
            </div>
          </div>
        </details>
      </div>
    </Modal>
  )
}
export function PreviewBanner({ close }: { close: () => void }) {
  const t = useT()
  return (
    <div className="notice">
      <FileJson size={16} />
      {t('临时文件对比 · 未写入本地记录', 'File preview · not saved')}
      <button className="ml-auto inline-flex items-center gap-1" onClick={close}>
        <X size={15} />
        {t('退出预览', 'Exit preview')}
      </button>
    </div>
  )
}
