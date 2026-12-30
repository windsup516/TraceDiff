import { useEffect, useMemo, useRef, useState, type MouseEvent } from 'react'
import {
  Background,
  BackgroundVariant,
  BaseEdge,
  Handle,
  MarkerType,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useNodesInitialized,
  useNodesState,
  useReactFlow,
  useStore,
  getBezierPath,
  type NodeProps,
  type EdgeProps,
  type Edge,
  type Node,
} from '@xyflow/react'
import dagre from '@dagrejs/dagre'
import {
  ArrowRight,
  Focus,
  ScanSearch,
  ChevronRight,
  Timer,
  FileDiff,
  TriangleAlert,
  Maximize2,
  Minimize2,
  Minus,
  Network,
  Plus,
  Scan,
} from 'lucide-react'
import { Badge, displayName, IconButton, nodeIcon, num, pct, reason, signed, useT } from './core'
import type { Item, Report, Status, View } from './types'

type Data = { item: Item; vertical: boolean; view: View; muted: boolean }
type TraceNode = Node<Data, 'trace'>
type TraceEdge = Edge<{ detour: boolean; vertical: boolean; state: string }, 'trace'>
const width = 195,
  height = 126,
  gap = 63

function NodeCard({ data: { item: n, view, vertical, muted } }: NodeProps<TraceNode>) {
  const t = useT()
  const Icon = nodeIcon(n.node_id)
  const parents = view === 'base' ? n.topology.parents_before : n.topology.parents_after
  let state: Status = n.status
  if (view !== 'merged') state = n[view]?.status === 'error' ? 'error' : 'unchanged'
  const msg = n.latency.regressed
    ? n.latency.delta_pct == null
      ? t('从零增加', 'From 0')
      : pct(n.latency.delta_pct)
    : n.io_diff.output_changed
      ? t('输出漂移', 'IO drift')
      : n.io_diff.input_changed
        ? t('输入变化', 'Input diff')
        : n.status === 'error'
          ? n.target?.error?.type
          : n.status === 'changed'
            ? reason(n.reasons[0], t)
            : n.status === 'unchanged'
              ? pct(n.latency.delta_pct)
              : null
  const title = displayName(n, t)
  return (
    <div
      className={`node-card tone-${state} ${muted ? 'muted-node' : ''}`}
      title={title + ' · ' + n.node_id}
      data-node={n.node_id}
    >
      <Handle type="target" id="in" position={vertical ? Position.Top : Position.Left} />
      <div className="node-head">
        <div className="node-icon">
          <Icon size={18} strokeWidth={1.85} />
        </div>
        {view === 'merged' || state === 'error' ? (
          <Badge state={state} compact />
        ) : (
          <span className="node-time">+{num(n[view]!.start_us / 1000)} ms</span>
        )}
      </div>
      <div className="node-title truncate">{title}</div>
      <div
        className={
          'node-bottom ' +
          (num(n.base?.latency_ms).length + num(n.target?.latency_ms).length > 8 ? 'long-time' : '')
        }
      >
        {view === 'merged' ? (
          <>
            <div className="node-latency">
              <span>{num(n.base?.latency_ms)}</span>
              <ArrowRight size={13} />
              <strong>{num(n.target?.latency_ms)}</strong>
              <small>ms</small>
            </div>
            {msg && (
              <span className="node-note truncate">
                {n.status === 'error' ? n.target?.error?.message.match(/^\d{3}/)?.[0] || 'ERR' : msg}
              </span>
            )}
          </>
        ) : (
          <>
            <strong>{num(n[view]?.latency_ms)} ms</strong>
            <span className="node-time">
              {parents.length} {t('上游', 'parents')}
            </span>
          </>
        )}
      </div>
      <Handle type="source" id="out" position={vertical ? Position.Bottom : Position.Right} />
    </div>
  )
}

function TraceLink(p: EdgeProps<TraceEdge>) {
  const { sourceX: x, sourceY: y, targetX: x2, targetY: y2, data } = p
  let path = getBezierPath(p)[0]
  if (data?.detour && !data.vertical && Math.abs(y2 - y) < 5 && x2 - x > 140) {
    const bottom = y + height / 2 + 18
    path = `M${x},${y} h12 q14,0 14,14 V${bottom - 14} q0,14 14,14 H${x2 - 40} q14,0 14,-14 V${y2 + 14} q0,-14 14,-14 H${x2}`
  } else if (data?.detour && data.vertical && Math.abs(x2 - x) < 5 && y2 - y > 150) {
    const right = x + width / 2 + 24
    path = `M${x},${y} v10 q0,10 10,10 H${right - 10} q10,0 10,10 V${y2 - 30} q0,10 -10,10 H${x2 + 10} q-10,0 -10,10 V${y2}`
  }
  return <BaseEdge id={p.id} path={path} style={p.style} markerEnd={p.markerEnd} />
}
const nodeTypes = { trace: NodeCard }
const edgeTypes = { trace: TraceLink }

function layout(
  diff: Report,
  view: View,
  only: boolean,
  vertical: boolean,
  focus: Set<string> | null,
  light: boolean,
) {
  const rows = diff.nodes.filter(
    (n) => (view === 'merged' || n[view]) && (!only || n.status !== 'unchanged'),
  )
  // Never use user-provided IDs as object keys in a graph library.
  const ids = new Map(rows.map((n, i) => [n.node_id, 'n' + i]))
  const links = diff.edges.filter(
    (e) =>
      ids.has(e.source) &&
      ids.has(e.target) &&
      (view === 'merged' ? e.layout : view === 'base' ? e.status !== 'added' : e.status !== 'removed'),
  )
  const graph = new dagre.graphlib.Graph()
  graph.setGraph({
    rankdir: vertical ? 'TB' : 'LR',
    nodesep: 52,
    ranksep: vertical ? 48 : gap,
    ranker: 'longest-path',
  })
  graph.setDefaultEdgeLabel(() => ({}))
  for (const id of ids.values()) graph.setNode(id, { width, height })
  for (const e of links) graph.setEdge(ids.get(e.source)!, ids.get(e.target)!)
  dagre.layout(graph)
  const nodes: TraceNode[] = rows.map((n) => {
    const id = ids.get(n.node_id)!
    const { x, y } = graph.node(id)
    return {
      id,
      type: 'trace',
      position: { x: x - width / 2, y: y - height / 2 },
      data: { item: n, vertical, view, muted: !!focus && !focus.has(n.node_id) },
      width,
      height,
      ariaLabel: n.name + ' · ' + n.node_id,
      focusable: true,
      draggable: true,
      selectable: true,
    }
  })
  const edges: TraceEdge[] = links.map((e, i) => {
    const dest = rows.find((n) => n.node_id === e.target)!
    const bad = view === 'merged' ? dest.status === 'error' : dest[view]?.status === 'error'
    const state = view === 'merged' ? e.status : 'unchanged'
    const color = bad
      ? '#f26975'
      : state === 'added'
        ? light
          ? '#2776da'
          : '#5e9cff'
        : state === 'removed'
          ? light
            ? '#8392a4'
            : '#657484'
          : light
            ? '#748799'
            : '#8494a8'
    return {
      id: 'e' + i,
      type: 'trace',
      source: ids.get(e.source)!,
      target: ids.get(e.target)!,
      sourceHandle: 'out',
      targetHandle: 'in',
      data: { detour: true, vertical, state },
      style: {
        stroke: color,
        strokeWidth: 1.7,
        strokeDasharray: state === 'removed' ? '5 5' : undefined,
      },
      markerEnd: { type: MarkerType.ArrowClosed, width: 13, height: 13, color },
    }
  })
  return { nodes, edges }
}
type Props = { diff: Report; choose: (n: Item) => void; focus: Set<string> | null; light: boolean }
export default function Topology(props: Props) {
  return (
    <ReactFlowProvider>
      <Canvas {...props} />
    </ReactFlowProvider>
  )
}
function Canvas({ diff, choose, focus, light }: Props) {
  const t = useT()
  const [view, setView] = useState<View>('merged')
  const [only, setOnly] = useState(false)
  const [full, setFull] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  const [vertical, orient] = useState(() => window.innerWidth < 720)
  const large = diff.nodes.length > 200
  const graph = useMemo(
    () => (large ? { nodes: [], edges: [] } : layout(diff, view, only, vertical, focus, light)),
    [diff, view, only, vertical, focus, light, large],
  )
  const [nodes, setNodes, onNodesChange] = useNodesState<TraceNode>(graph.nodes)
  const api = useReactFlow<TraceNode, TraceEdge>()
  const zoom = useStore((s) => s.transform[2])
  const ready = useNodesInitialized()
  const fit = (duration = 230) =>
    api.fitView({
      padding: vertical
        ? { x: '28px', top: '20px', bottom: '42px' }
        : { x: 0.04, top: '22px', bottom: '58px' },
      maxZoom: 1.15,
      duration,
    })
  useEffect(() => {
    setNodes(graph.nodes)
  }, [graph, setNodes])
  useEffect(() => {
    if (!ready) return
    const handle = requestAnimationFrame(() => {
      void fit(0)
    })
    return () => cancelAnimationFrame(handle)
  }, [ready, graph, vertical, full])
  useEffect(() => {
    const el = ref.current
    if (!el) return
    let timer: number | undefined
    const obs = new ResizeObserver(([entry]) => {
      orient(entry.contentRect.width < 690)
      window.clearTimeout(timer)
      timer = window.setTimeout(() => {
        void fit(0)
      }, 80)
    })
    obs.observe(el)
    return () => {
      obs.disconnect()
      window.clearTimeout(timer)
    }
  }, [vertical])
  useEffect(() => {
    if (!full) return
    const esc = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !document.querySelector('dialog[open]')) setFull(false)
    }
    window.addEventListener('keydown', esc)
    const old = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => {
      window.removeEventListener('keydown', esc)
      document.body.style.overflow = old
    }
  }, [full])
  const toggles: View[] = ['merged', 'base', 'target']
  const views = { merged: t('合并', 'Merged'), base: t('基准', 'Base'), target: t('目标', 'Target') }
  const openNode = (_: MouseEvent, n: TraceNode) => choose(n.data.item)
  return (
    <section
      className={
        'panel topology ' +
        (full ? 'topo-full ' : '') +
        (!vertical &&
        graph.nodes.length > 1 &&
        Math.max(...graph.nodes.map((n) => n.position.y)) -
          Math.min(...graph.nodes.map((n) => n.position.y)) >
          height
          ? 'branched'
          : '')
      }
      ref={ref}
      aria-label={t('架构拓扑', 'Topology')}
    >
      <header className="panel-head">
        <h2>
          <Network size={17} />
          {t('架构拓扑', 'Topology')}{' '}
          <span className="meta-count">
            {large ? diff.nodes.length : nodes.length} {t('节点', 'nodes')} ·{' '}
            {large ? diff.edges.length : graph.edges.length} {t('连接', 'edges')}
          </span>
        </h2>
        <div className="topo-tools">
          <button
            className={'show-changes ' + (only ? 'on' : '')}
            onClick={() => setOnly(!only)}
            aria-pressed={only}
          >
            <span className="switch">
              <i />
            </span>
            {t('仅看变更', 'Changes only')}
          </button>
          <div className="segmented">
            {toggles.map((key) => (
              <button key={key} aria-pressed={key === view} onClick={() => setView(key)}>
                {views[key]}
              </button>
            ))}
          </div>
          <IconButton
            extra="full-btn"
            label={full ? t('退出全屏', 'Exit full screen') : t('全屏', 'Full screen')}
            onClick={() => setFull(!full)}
          >
            {full ? <Minimize2 size={16} /> : <Maximize2 size={16} />}
          </IconButton>
        </div>
      </header>
      <div
        className="graph-wrap"
        onKeyDown={(event) => {
          if (event.key === 'Enter') {
            const id = (event.target as HTMLElement)
              .closest('.react-flow__node')
              ?.getAttribute('data-id')
            const node = nodes.find((n) => n.id === id)
            if (node) choose(node.data.item)
          }
        }}
      >
        {!nodes.length ? (
          <div className="empty">
            <Focus size={25} />
            {large
              ? t(
                  '超过 200 个节点，使用下方明细与瀑布图查看。',
                  'Over 200 nodes. Inspect the table and waterfall below.',
                )
              : t('此视图没有节点', 'No nodes match this view')}
          </div>
        ) : (
          <ReactFlow<TraceNode, TraceEdge>
            nodes={nodes}
            edges={graph.edges}
            nodeTypes={nodeTypes}
            edgeTypes={edgeTypes}
            onNodeClick={openNode}
            onNodesChange={onNodesChange}
            nodesConnectable={false}
            edgesFocusable={false}

            minZoom={0.04}
            maxZoom={2.5}
            fitView
            fitViewOptions={{ padding: 0.075, maxZoom: 1.15 }}
            deleteKeyCode={null}
            zoomOnScroll={false}
            zoomOnDoubleClick={false}
            zoomOnPinch
            preventScrolling={false}
            colorMode={light ? 'light' : 'dark'}
            proOptions={{ hideAttribution: true }}
          >
            <Background
              variant={BackgroundVariant.Dots}
              gap={18}
              size={1.1}
              color={light ? '#ccd6e1' : '#293440'}
            />
          </ReactFlow>
        )}
        <div className="graph-legend">
          {view === 'merged' && (
            <>
              <span>
                <i />
                {t('共用连线', 'Shared')}
              </span>
              <span>
                <i className="new-line" />
                {t('新增连线', 'Added')}
              </span>
              <span>
                <i className="old-line" />
                {t('移除连线', 'Removed')}
              </span>
            </>
          )}
        </div>
        <div className="zoom-tools">
          <IconButton label={t('缩小', 'Zoom out')} onClick={() => void api.zoomOut()}>
            <Minus size={15} />
          </IconButton>
          <button title={t('还原至 100%', 'Reset to 100%')} onClick={() => void api.zoomTo(1)}>
            {Math.round(zoom * 100)}%
          </button>
          <IconButton label={t('放大', 'Zoom in')} onClick={() => void api.zoomIn()}>
            <Plus size={15} />
          </IconButton>
          <span />
          <IconButton label={t('适应画布', 'Fit view')} onClick={() => void fit()}>
            <Scan size={16} />
          </IconButton>
        </div>
      </div>
      {view === 'merged' && !full && <Leads diff={diff} choose={choose} />}
    </section>
  )
}

function Leads({ diff, choose }: { diff: Report; choose: (n: Item) => void }) {
  const t = useT()
  const d = diff.diagnostics
  const get = (id: string | null) => diff.nodes.find((n) => n.node_id === id)
  const slow = get(d.slowest_regression)
  const err = get(d.errors[0])
  const drift = get(d.same_input_drift[0])
  if (!slow && !err && !drift) return null
  return (
    <div className="leads">
      <span>
        <ScanSearch size={16} />
        {t('优先排查', 'Inspect first')}
      </span>
      {err && (
        <button data-inspect={err.node_id} onClick={() => choose(err)}>
          <TriangleAlert size={15} className="error-text" />
          {displayName(err, t)}
          <strong className="error-text">{err.target?.error?.type}</strong>
          <ChevronRight size={13} />
        </button>
      )}
      {slow && slow !== err && (
        <button data-inspect={slow.node_id} onClick={() => choose(slow)}>
          <Timer size={15} />
          {displayName(slow, t)}
          <strong className="warning-text">{signed(slow.latency.delta_ms)} ms</strong>
          <ChevronRight size={13} />
        </button>
      )}
      {drift && (
        <button data-inspect={drift.node_id} onClick={() => choose(drift)}>
          <FileDiff size={15} />
          {displayName(drift, t)}
          <strong>{t('输入一致，输出变化', 'Same recorded input, different output')}</strong>
          <ChevronRight size={13} />
        </button>
      )}
    </div>
  )
}
