import { createContext, useContext, useEffect, useRef, type ReactNode } from 'react'
import {
  AlertCircle,
  ArrowDownRight,
  ArrowUpRight,
  Boxes,
  Braces,
  Check,
  CircleCheck,
  CircleMinus,
  CirclePlus,
  Cpu,
  GitBranch,
  Inbox,
  Minus,
  ShieldCheck,
  TriangleAlert,
  Undo2,
  X,
  type LucideIcon,
} from 'lucide-react'
import type { Item, Lang, Status, T, Timing } from './types'

export const Locale = createContext<Lang>('zh')
export const translate =
  (lang: Lang): T =>
  (zh, en) =>
    lang === 'zh' ? zh : en
export const useT = () => translate(useContext(Locale))
export const statuses: Status[] = ['unchanged', 'changed', 'added', 'removed', 'error']
export const stateLabel = (s: Status, t: T) =>
  ({
    unchanged: t('一致', 'Unchanged'),
    changed: t('变更', 'Changed'),
    added: t('新增', 'Added'),
    removed: t('移除', 'Removed'),
    error: t('报错', 'Error'),
  })[s]
export const badgeIcon: Record<Status, LucideIcon> = {
  unchanged: CircleCheck,
  changed: TriangleAlert,
  added: CirclePlus,
  removed: CircleMinus,
  error: AlertCircle,
}
const icons: Record<string, LucideIcon> = {
  request: Inbox,
  gateway: ShieldCheck,
  router: GitBranch,
  model: Cpu,
  format: Braces,
  fallback: Undo2,
}
export const nodeIcon = (id: string): LucideIcon => (Object.hasOwn(icons, id) ? icons[id] : Boxes)
export const displayName = (n: Item, t: T) => {
  const en = (n.target ?? n.base)?.tags?.name_en
  return t(n.name, typeof en === 'string' ? en : n.name)
}
export function reason(s: string, t: T) {
  const labels: Record<string, string> = {
    code_changed: t('代码改动', 'Code edited'),
    calls_changed: t('调用次数变化', 'Call count changed'),
    parents_changed: t('上游变更', 'Parent changed'),
    node_added: t('新增节点', 'New node'),
    node_removed: t('未执行', 'Not observed'),
    execution_error: t('执行报错', 'Execution error'),
    recovered: t('异常恢复', 'Recovered'),
    renamed: t('名称变更', 'Renamed'),
    input_changed: t('输入变化', 'Input changed'),
    output_changed: t('输出漂移', 'Output drift'),
    latency_regressed: t('耗时回退', 'Slower'),
    faster: t('耗时缩短', 'Faster'),
    CASE_MISMATCH: t('测试场景不同，请先核对两次请求是否可比。', 'Cases differ. Check comparability.'),
    HISTORICAL_CYCLE: t(
      '部分历史连线会形成环，请切换基准视图查看。',
      'See Base for historical edges that form cycles.',
    ),
    OPS_TRUNCATED: t('超出单项 5,000 处变化的显示上限。', 'The 5,000 edit limit was reached.'),
    LIMITED_CAPTURE: t(
      '部分数据未完整采集，请在详情核对采集范围。',
      'Capture was limited. Inspect node details.',
    ),
    TARGET_RUN_FAILED: t('目标运行失败。', 'Target run failed.'),
    METADATA_ONLY: t('未采集输入输出', 'I/O not captured'),
    SAMPLED_IO: t('只记录前 8 次输入输出', 'First 8 I/O samples only'),
    POSITIONAL_ID: t(
      '同名步骤按开始顺序对齐，请核对顺序',
      'Repeated name; verify chronological alignment',
    ),
    SUSPENDED: t('部分调用未结束', 'Some calls did not finish'),
    GENERATOR_OUTPUT_OMITTED: t('未记录生成器的产出值', 'Yielded values omitted'),
    TRUNCATED: t('部分内容超长已截断', 'Payload truncated'),
    UNSUPPORTED_TYPE: t('有对象未能转为 JSON', 'Some values not representable in JSON'),
  }
  return Object.hasOwn(labels, s) ? labels[s] : s
}

export const num = (v: number | undefined | null) => (v == null ? '—' : Number(v.toFixed(3)).toString())
export const signed = (v: number | null) => (v == null ? '—' : (v > 0 ? '+' : '') + num(v))
export const pct = (value: number | null) =>
  value == null
    ? '—'
    : value !== 0 && Math.abs(value) < 0.01
      ? value > 0
        ? '+<0.01%'
        : '−<0.01%'
      : (value > 0 ? '+' : '') + Number(value.toFixed(2)) + '%'
export const clipId = (s: string) => (s.length > 15 ? s.slice(0, 8) + '…' + s.slice(-4) : s)
export const dateLabel = (s: string) =>
  new Date(s).toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  })
export function Delta({ time, plain = false }: { time: Timing; plain?: boolean }) {
  const t = useT()
  const d = time.delta_ms
  const Icon = d == null || d === 0 ? Minus : d < 0 ? ArrowDownRight : ArrowUpRight
  const txt = time.trend === 'from_zero' ? t('从零增加', 'From 0') : pct(time.delta_pct)
  return (
    <span
      className={`delta ${plain ? 'plain' : ''} ${d == null || d === 0 ? 'neutral' : d > 0 ? 'up' : 'down'}`}
      title={d == null ? '—' : signed(d) + ' ms'}
    >
      {!plain && d !== null && d !== 0 && <Icon size={14} />}
      {txt}
    </span>
  )
}
export function Badge({ state, compact = false }: { state: Status; compact?: boolean }) {
  const t = useT()
  const Icon = badgeIcon[state]
  return (
    <span className={`badge tone-${state}`}>
      {compact ? <i /> : <Icon size={13} />} {stateLabel(state, t)}
    </span>
  )
}
export function IconButton({
  onClick,
  label,
  children,
  extra = '',
  disabled = false,
}: {
  onClick: () => void
  label: string
  children: ReactNode
  extra?: string
  disabled?: boolean
}) {
  return (
    <button
      className={'icon-btn ' + extra}
      title={label}
      aria-label={label}
      onClick={onClick}
      disabled={disabled}
    >
      {children}
    </button>
  )
}
export function Modal({
  title,
  onClose,
  children,
  drawer = false,
  wide = false,
}: {
  title: string
  onClose: () => void
  children: ReactNode
  drawer?: boolean
  wide?: boolean
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const t = useT()
  useEffect(() => {
    const d = ref.current!
    d.showModal()
    const old = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => {
      d.close()
      document.body.style.overflow = old
    }
  }, [])
  return (
    <dialog
      ref={ref}
      className={drawer ? 'drawer' : wide ? 'modal wide' : 'modal'}
      aria-label={title}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
      onCancel={(e) => {
        e.preventDefault()
        onClose()
      }}
    >
      <div className="dialog-inner">
        <header className="dialog-head">
          <h2>{title}</h2>
          <IconButton onClick={onClose} label={t('关闭', 'Close')}>
            <X size={19} />
          </IconButton>
        </header>
        {children}
      </div>
    </dialog>
  )
}
export function CopyButton({ value, label }: { value: string; label?: string }) {
  const t = useT()
  const btn = useRef<HTMLButtonElement>(null)
  return (
    <button
      ref={btn}
      className="btn quiet small-btn"
      onClick={async () => {
        const button = btn.current!
        try {
          await navigator.clipboard.writeText(value)
          button.dataset.state = 'ok'
        } catch {
          button.dataset.state = 'error'
        }
        window.setTimeout(() => {
          button.dataset.state = ''
        }, 2000)
      }}
    >
      <span className="normal-copy">{label || t('复制', 'Copy')}</span>
      <span className="done-copy">
        <Check size={13} />
        {t('已复制', 'Copied')}
      </span>
      <span className="fail-copy">{t('请手动复制', 'Copy manually')}</span>
    </button>
  )
}
export function orderNodes(nodes: Item[]) {
  return [...nodes].sort(
    (a, b) =>
      (a.target ?? a.base)!.start_us - (b.target ?? b.base)!.start_us ||
      a.node_id.localeCompare(b.node_id),
  )
}
