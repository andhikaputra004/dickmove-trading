import { useEffect, useRef, useState } from 'react'
import { api, HttpError, type Dataset, type Day, type Project, type ProjectDetail, type Run } from './api'
import { BacktestPanel } from './BacktestPanel'
import { ActiveProjectStrip, ProjectsPanel, sanitizeActiveProjectId } from './ProjectsPanel'
import { BUILTIN_INDICATORS, ChartController, precisionOf, TIMEFRAMES, type Magnet, type View } from './chart'
import { formatTime, parseUtc } from './format'
import { restyled, styleFor } from './drawings'
import { ImportDialog } from './ImportDialog'
import { FLOATING, TOOLS } from './overlays'
import { FloatingToolbar } from './FloatingToolbar'
import { ParamsForm } from './ParamsForm'
import { LabPanel } from './LabPanel'
import { PaperPanel } from './PaperPanel'
import { ReplayController } from './replay'
import { nextEvent } from './simulation'
import { SimulationBar } from './SimulationBar'
import { useDrawings } from './useDrawings'
import { useScriptIndicators } from './useScriptIndicators'
import { Button, Callout, CheckBoxItem, Dropdown, IconButton, Input } from './ui'

const DAY_ZONES: [string, string][] = [['America/New_York', 'New York'], ['UTC', 'UTC'], ['Asia/Jakarta', 'WIB'], ['Europe/London', 'London'], ['Etc/GMT-2', 'GMT+2'], ['Etc/GMT-3', 'GMT+3']]
const DEFAULT_DAY: Day = { day_tz: 'America/New_York', day_hour: 17 }
const SPEEDS = [0.5, 1, 2, 5, 10, 25, 50]

function stored<T>(key: string, fallback: T): T {
  try { return JSON.parse(localStorage.getItem(key) ?? '') as T } catch { return fallback }
}

export function App() {
  const container = useRef<HTMLDivElement>(null)
  const [controller, setController] = useState<ChartController | null>(null)
  const [datasets, setDatasets] = useState<Dataset[]>([])
  const [datasetId, setDatasetId] = useState(() => stored('dataset', ''))
  const [timeframe, setTimeframe] = useState(() => stored('timeframe', 'H1'))
  const [day, setDay] = useState<Day>(() => stored('dayBoundary', DEFAULT_DAY))
  const [anchor, setAnchor] = useState<number | null>(null)
  const [error, setError] = useState('')
  const [showData, setShowData] = useState(false)
  const [showBacktest, setShowBacktest] = useState(false)
  const [showProjects, setShowProjects] = useState(false)
  const [projectsEnabled, setProjectsEnabled] = useState(true)
  const [projects, setProjects] = useState<Project[]>([])
  const [activeProjectId, setActiveProjectId] = useState(() => stored('activeProject', ''))
  const [activeProjectDetail, setActiveProjectDetail] = useState<ProjectDetail | null>(null)
  const [showLab, setShowLab] = useState(false)
  const [showPaper, setShowPaper] = useState(false)
  /** a lab opportunity to replay once the chart shows its dataset on M15 */
  const pendingLab = useRef<{ datasetId: string; time: number } | null>(null)
  const [labRequest, setLabRequest] = useState(0)
  const [builtins, setBuiltins] = useState<string[]>(() => stored('indicators', ['VOL']))
  const [run, setRun] = useState<Run | null>(null)
  /** the backtest run being played back on the chart */
  const [simulation, setSimulation] = useState<Run | null>(null)
  const [simulationRequest, setSimulationRequest] = useState(0)
  /** a candle clicked while picking, waiting for the user to confirm the replay start */
  const [pending, setPending] = useState<{ time: number; x: number; y: number } | null>(null)
  const [startText, setStartText] = useState('')
  const downPos = useRef<{ x: number; y: number } | null>(null)
  const pendingSimulation = useRef<{ run: Run; cursor: number } | null>(null)
  const [tool, setTool] = useState<string | null>(null)
  const [magnet, setMagnet] = useState<Magnet>('normal')
  const [color, setColor] = useState('#2962ff')
  const [width, setWidth] = useState(1)
  const [picking, setPicking] = useState(false)
  const [interval, setStepInterval] = useState('chart')
  const [, setReplayVersion] = useState(0)

  const dataset = datasets.find((d) => d.id === datasetId) ?? null
  const timeframes = Object.keys(TIMEFRAMES).filter((t) => !dataset || TIMEFRAMES[t].seconds >= Math.min(dataset.base_seconds, 86400))
  const view = useRef<View | null>(null)
  const fail = (e: Error) => setError(e.message)

  const latest = useRef({ interval, dataset, timeframe })
  latest.current = { interval, dataset, timeframe }

  const replayRef = useRef<ReplayController | null>(null)
  const scripts = useScriptIndicators(controller, view)
  const refreshScripts = useRef(scripts.refresh)
  refreshScripts.current = scripts.refresh
  const drawings = useDrawings(controller, dataset?.symbol, fail)

  if (!replayRef.current) {
    replayRef.current = new ReplayController({
      fetchStep: (cursor) => {
        const current = view.current!
        const chosen = latest.current.interval
        const step = chosen === 'chart' || TIMEFRAMES[chosen].seconds > TIMEFRAMES[current.timeframe].seconds ? current.timeframe : chosen
        return api.step(current.datasetId, { cursor, timeframe: current.timeframe, interval: step, day_tz: current.day_tz, day_hour: current.day_hour })
      },
      apply: (result) => chartRef.current?.advance(view.current!, result.cursor, result.candles),
      onChange: () => setReplayVersion((v) => v + 1),
      onError: fail,
    })
  }
  const replay = replayRef.current
  const chartRef = useRef<ChartController | null>(null)

  useEffect(() => {
    const element = container.current!
    const created = new ChartController(element, {
      onError: fail,
      onData: () => {
        // what the chart currently holds, for tests and debugging
        const range = chartRef.current?.range()
        element.dataset.last = String(range?.last ?? '')
        void refreshScripts.current()
        setReplayVersion((v) => v + 1)
      },
    })
    chartRef.current = created
    created.chart.subscribeAction('onVisibleRangeChange', () => { element.dataset.inView = String(created.visibleLast() ?? '') })
    setController(created)
    const observer = new ResizeObserver(() => created.chart.resize())
    observer.observe(container.current!)
    return () => { observer.disconnect(); replay.exit(); created.destroy() }
  }, [])

  async function reloadDatasets(imported?: Dataset) {
    try {
      const list = await api.datasets()
      setDatasets(list)
      if (imported) setDatasetId(imported.id)
      else if (!list.some((d) => d.id === datasetId)) setDatasetId(list[0]?.id ?? '')
    } catch (e) { fail(e as Error) }
  }
  useEffect(() => { void reloadDatasets() }, [])
  // data imported elsewhere (another tab, the API) shows up without a manual reload
  const refreshDatasets = useRef(reloadDatasets)
  refreshDatasets.current = reloadDatasets
  useEffect(() => {
    const onFocus = () => void refreshDatasets.current()
    window.addEventListener('focus', onFocus)
    return () => window.removeEventListener('focus', onFocus)
  }, [])

  async function reloadProjects() {
    try {
      const list = await api.projects()
      setProjectsEnabled(true)
      setProjects(list)
      setActiveProjectId((prev) => sanitizeActiveProjectId(prev, list))
    } catch (e) {
      if (e instanceof HttpError && e.status === 404) {
        setProjectsEnabled(false)
        setShowProjects(false)
        setProjects([])
        setActiveProjectId('')
        setActiveProjectDetail(null)
      }
    }
  }
  useEffect(() => { void reloadProjects() }, [])

  useEffect(() => {
    if (!projectsEnabled || !activeProjectId) { setActiveProjectDetail(null); return }
    let live = true
    api.project(activeProjectId).then((d) => live && setActiveProjectDetail(d)).catch(() => live && setActiveProjectDetail(null))
    return () => { live = false }
  }, [projectsEnabled, activeProjectId, projects])

  useEffect(() => {
    localStorage.setItem('dataset', JSON.stringify(datasetId))
    localStorage.setItem('timeframe', JSON.stringify(timeframe))
    localStorage.setItem('dayBoundary', JSON.stringify(day))
    localStorage.setItem('indicators', JSON.stringify(builtins))
    localStorage.setItem('activeProject', JSON.stringify(activeProjectId))
  }, [datasetId, timeframe, day, builtins, activeProjectId])

  // a different symbol ends the replay; a different timeframe keeps its position
  useEffect(() => { replay.exit(); setPicking(false); setPending(null); setAnchor(null); setSimulation(null) }, [datasetId])
  useEffect(() => { if (dataset && !timeframes.includes(timeframe)) setTimeframe(timeframes[0]) }, [dataset?.id])

  async function load() {
    if (!controller || !dataset || !timeframes.includes(timeframe)) return
    const pending = pendingSimulation.current
    // only once the chart shows what the run used; a dataset switch has ended the previous replay by now
    if (pending && pending.run.dataset_id === dataset.id && pending.run.timeframe === timeframe
      && pending.run.day_tz === day.day_tz && pending.run.day_hour === day.day_hour) {
      pendingSimulation.current = null
      replay.start(pending.cursor, pending.run.last ?? null)
      setSimulation(pending.run)
    }
    const next: View = { datasetId: dataset.id, symbol: dataset.symbol, timeframe, cursor: replay.cursor, anchor: replay.cursor === null ? anchor : null, ...day }
    view.current = next
    try {
      const sample = await api.candles(dataset.id, { timeframe, limit: 200, until: next.cursor, ...day })
      if (view.current !== next) return
      next.cursor = replay.cursor
      setError('')
      controller.show(next, precisionOf(sample.candles))
      const lab = pendingLab.current
      pendingLab.current = null
      if (lab && lab.datasetId === next.datasetId && next.timeframe === 'M15' && next.day_tz === 'America/New_York' && next.day_hour === 17) {
        await startReplay(lab.time)
      }
    } catch (e) { fail(e as Error) }
  }
  useEffect(() => { replay.interrupt(); void load() }, [controller, dataset?.id, timeframe, day.day_tz, day.day_hour, anchor, simulationRequest, labRequest])

  useEffect(() => { BUILTIN_INDICATORS.forEach((name) => controller?.toggleBuiltin(name, builtins.includes(name))) }, [controller, builtins])
  useEffect(() => { controller?.setTrades(run && run.dataset_id === datasetId ? run.trades : []) }, [controller, run, datasetId])

  async function startReplay(timestamp: number, limit: number | null = null) {
    const current = view.current
    if (!current) return
    setPicking(false)
    setPending(null)
    try {
      const first = await api.step(current.datasetId, { cursor: timestamp - 1, timeframe: current.timeframe, interval: current.timeframe, day_tz: current.day_tz, day_hour: current.day_hour })
      if (view.current?.datasetId !== current.datasetId || view.current.timeframe !== current.timeframe) return
      replay.start(first.cursor, limit)
      void load()
    } catch (e) { fail(e as Error) }
  }

  /** Play a finished run back from its first candle. */
  async function simulate(target: Run, from = target.start) {
    try {
      const step = await api.step(target.dataset_id, { cursor: from - 1, timeframe: target.timeframe, interval: target.timeframe, day_tz: target.day_tz, day_hour: target.day_hour })
      pendingSimulation.current = { run: target, cursor: step.cursor }
      setPicking(false)
      setAnchor(null)
      setRun(target)
      setDatasetId(target.dataset_id)
      setDay({ day_tz: target.day_tz, day_hour: target.day_hour })
      setTimeframe(target.timeframe)
      setSimulationRequest((n) => n + 1)
    } catch (e) { fail(e as Error) }
  }

  /** Show a lab decision on the chart: M15, the lab's New York 17:00 day, replay standing at the decision. */
  function replayLab(target: string, time: number) {
    exitReplay()
    pendingLab.current = { datasetId: target, time }
    setDatasetId(target)
    setDay({ day_tz: 'America/New_York', day_hour: 17 })
    setTimeframe('M15')
    setLabRequest((n) => n + 1)
  }

  /** Another run (or none) on the chart ends the playback of the old one. */
  function showRun(next: Run | null) {
    if (simulation && next?.id !== simulation.id) exitReplay()
    setRun(next)
  }

  function exitReplay() {
    pendingSimulation.current = null
    setSimulation(null)
    replay.exit()
    setPicking(false)
    setAnchor(null)
    void load()
  }

  function pickTool(name: string | null) {
    setTool(name)
    controller?.cancelDrawing()
    controller?.clearMeasure()
    if (!name || !drawings.ready) return
    const styles = styleFor(color, width)
    controller?.startDrawing(name, name === 'textNote' ? 'Catatan' : null, styles, () => setTool(null))
  }

  /** Sets the style for new drawings and changes only the picked property of the selected one. */
  function restyle(change: { color?: string; width?: number }) {
    if (change.color) setColor(change.color)
    if (change.width) setWidth(change.width)
    if (drawings.selected) drawings.update(drawings.selected.id, { styles: restyled(drawings.selected.styles, change) })
  }

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.target as HTMLElement).closest('input, select, textarea, [role="listbox"], [role="dialog"], [role="menu"], [role="combobox"]')) return
      const mod = event.metaKey || event.ctrlKey
      if (event.key === 'Escape') { if (pending) { setPending(null); return } pickTool(null); setPicking(false) }
      else if ((event.key === 'Delete' || event.key === 'Backspace') && drawings.selected) drawings.remove(drawings.selected.id)
      else if (mod && event.key.toLowerCase() === 'z') { event.preventDefault(); if (event.shiftKey) drawings.redo(); else drawings.undo() }
      else if (mod && event.key.toLowerCase() === 'y') { event.preventDefault(); drawings.redo() }
      else if (event.shiftKey && event.key === 'ArrowRight') void replay.step()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  useEffect(() => {
    if (!controller) return
    const sync = (event: KeyboardEvent) => controller.holdMagnet(event.ctrlKey || event.metaKey)
    const release = () => controller.holdMagnet(false)
    window.addEventListener('keydown', sync)
    window.addEventListener('keyup', sync)
    window.addEventListener('blur', release)
    document.addEventListener('visibilitychange', release)
    return () => {
      window.removeEventListener('keydown', sync)
      window.removeEventListener('keyup', sync)
      window.removeEventListener('blur', release)
      document.removeEventListener('visibilitychange', release)
      release()
    }
  }, [controller])

  function jumpTo(target: Run, time: number) {
    if (replay.cursor !== null) { replay.exit(); setSimulation(null) }
    if (target.dataset_id !== datasetId) setDatasetId(target.dataset_id)
    setDay({ day_tz: target.day_tz, day_hour: target.day_hour }) // show the candles the run actually used
    setTimeframe(target.timeframe)
    // leave some candles after the entry so the whole trade start is readable
    const focus = time + 40 * TIMEFRAMES[target.timeframe].seconds * 1000
    if (anchor === focus) controller?.chart.scrollToTimestamp(focus)
    // after a dataset switch has cleared the old anchor
    setTimeout(() => setAnchor(focus))
  }

  const replaying = replay.cursor !== null
  const upcoming = simulation && replaying ? nextEvent(simulation, replay.cursor!) : null
  const selected = drawings.selected

  return (
    <div className="app">
      <nav className="topbar">
        <Dropdown label="Dataset" value={datasetId} placeholder="(belum ada data)" options={datasets.map((d) => ({ value: d.id, label: d.symbol }))} onChange={setDatasetId} onOpen={() => void reloadDatasets()} />
        <Button size="small" variant="secondary" onClick={() => setShowData(true)}>Data</Button>
        <span className="group">{timeframes.map((t) => <Button key={t} size="small" variant={t === timeframe ? 'primary' : 'secondary'} onClick={() => setTimeframe(t)}>{t}</Button>)}</span>
        <span className="inline">Hari mulai
          <Dropdown label="Jam batas hari" value={String(day.day_hour)} options={Array.from({ length: 24 }, (_, h) => ({ value: String(h), label: `${String(h).padStart(2, '0')}:00` }))} onChange={(v) => setDay({ ...day, day_hour: Number(v) })} />
          <Dropdown label="Zona batas hari" value={day.day_tz} options={DAY_ZONES.map(([value, label]) => ({ value, label }))} onChange={(v) => setDay({ ...day, day_tz: v })} />
        </span>
        <details className="menu">
          <summary>Indikator</summary>
          <div>
            {BUILTIN_INDICATORS.map((name) => (
              <CheckBoxItem key={name} label={name} checked={builtins.includes(name)} onChange={(on) => setBuiltins(on ? [...builtins, name] : builtins.filter((n) => n !== name))} />
            ))}
            <hr />
            <b>Python</b> <Button size="extra-small" variant="secondary" onClick={scripts.reload}>Muat ulang</Button>
            {scripts.available.map((info) => {
              const on = scripts.active.find((s) => s.name === info.name)
              return (
                <div key={info.name}>
                  <CheckBoxItem label={info.name} checked={!!on} onChange={(checked) => (checked ? scripts.add(info) : scripts.remove(info.name))} />
                  {info.error && <Callout variant="danger" description={info.error} />}
                  {on && <div className="params"><ParamsForm values={on.params} onChange={(p) => scripts.setParams(info.name, p)} /></div>}
                </div>
              )
            })}
          </div>
        </details>
        <label className="inline">Ke tanggal<Input type="datetime-local" size="small" disabled={replaying} onChange={(e) => { const time = parseUtc(e.target.value); if (!time || time > 0) setAnchor(time) }} /></label>
        <span className="group replay">
          {!replaying && <Button size="small" variant={picking ? 'primary' : 'secondary'} disabled={!dataset} onClick={() => { setPicking(!picking); setPending(null) }}>{picking ? 'Klik candle awal… (Esc batal)' : 'Replay'}</Button>}
          {replaying && (
            <>
              <Button size="small" variant="secondary" onClick={() => (replay.playing ? replay.pause() : replay.play())} disabled={replay.atEnd}>{replay.playing ? 'Pause' : 'Play'}</Button>
              <Button size="small" variant="secondary" onClick={() => void replay.step()} disabled={replay.atEnd} title="Shift + →">Step</Button>
              <Dropdown label="Kecepatan" value={String(replay.speed)} options={SPEEDS.map((s) => ({ value: String(s), label: `${s}×/detik` }))} onChange={(v) => { replay.speed = Number(v); setReplayVersion((n) => n + 1) }} />
              <Dropdown label="Langkah" value={interval} options={[{ value: 'chart', label: 'per candle chart' }, ...timeframes.filter((t) => TIMEFRAMES[t].seconds < TIMEFRAMES[timeframe].seconds).map((t) => ({ value: t, label: `per ${t}` }))]} onChange={setStepInterval} />
              <span data-testid="cursor">{formatTime(replay.cursor!)} UTC{replay.atEnd ? (simulation ? ' (selesai)' : ' (akhir data)') : ''}</span>
              {simulation && <Button size="small" variant="secondary" disabled={upcoming === null} onClick={() => void startReplay(upcoming!, simulation.last ?? null)}>Trade berikutnya</Button>}
              <Button size="small" variant="secondary" onClick={exitReplay}>Keluar replay</Button>
            </>
          )}
          {!replaying && (
            <>
              <label className="inline">Replay dari<Input type="datetime-local" size="small" aria-label="Replay dari tanggal" value={startText} disabled={!dataset} onChange={(e) => setStartText(e.target.value)} /></label>
              <Button size="small" variant="secondary" disabled={!dataset || !parseUtc(startText)} onClick={() => void startReplay(parseUtc(startText)!)}>Mulai</Button>
            </>
          )}
        </span>
        {projectsEnabled && (
          <Button size="small" variant={showProjects ? 'primary' : 'secondary'} onClick={() => setShowProjects(!showProjects)}>
            Proyek{activeProjectId ? ' •' : ''}
          </Button>
        )}
        <Button size="small" variant={showBacktest ? 'primary' : 'secondary'} onClick={() => { setShowBacktest(!showBacktest); setShowLab(false); setShowPaper(false) }}>Backtest</Button>
        <Button size="small" variant={showLab ? 'primary' : 'secondary'} onClick={() => { setShowLab(!showLab); setShowBacktest(false); setShowPaper(false) }}>Lab</Button>
        <Button size="small" variant={showPaper ? 'primary' : 'secondary'} onClick={() => { setShowPaper(!showPaper); setShowBacktest(false); setShowLab(false) }}>Paper</Button>
      </nav>

      {projectsEnabled && (
        <ActiveProjectStrip
          project={projects.find((p) => p.id === activeProjectId) ?? null}
          detail={activeProjectDetail}
          onOpen={() => setShowProjects(true)}
          onClear={() => setActiveProjectId('')}
        />
      )}

      {(error || scripts.error) && (
        <div className="banner" role="alert">
          <Callout variant="danger" description={error || scripts.error} />
          <Button size="extra-small" variant="tertiary" aria-label="Tutup pesan" onClick={() => setError('')}>×</Button>
        </div>
      )}

      {simulation && replaying && <SimulationBar run={simulation} cursor={replay.cursor!} price={controller?.lastClose(replay.cursor!) ?? null} />}

      <div className="workspace">
        <aside className="tools" aria-label="Alat gambar">
          <IconButton size="small" variant={tool === null ? 'primary' : 'tertiary'} aria-pressed={tool === null} title="Kursor (Esc)" aria-label="Kursor" icon="↖" onClick={() => pickTool(null)} />
          {TOOLS.filter((t) => !FLOATING.includes(t.name)).map((t) => <IconButton key={t.name} size="small" variant={tool === t.name ? 'primary' : 'tertiary'} aria-pressed={tool === t.name} title={t.label} aria-label={t.label} disabled={!drawings.ready} icon={t.icon} onClick={() => pickTool(t.name)} />)}
          <hr />
          <IconButton size="small" variant={magnet !== 'normal' ? 'primary' : 'tertiary'} title={`Magnet: ${magnet} (tahan Ctrl untuk magnet sementara)`} aria-label="Magnet" icon={magnet === 'strong_magnet' ? '🧲+' : '🧲'} onClick={() => {
            const next: Magnet = magnet === 'normal' ? 'weak_magnet' : magnet === 'weak_magnet' ? 'strong_magnet' : 'normal'
            setMagnet(next); controller?.setMagnet(next)
          }} />
          <IconButton size="small" variant="tertiary" title="Undo (Ctrl/Cmd+Z)" aria-label="Undo" disabled={!drawings.canUndo} icon="↶" onClick={drawings.undo} />
          <IconButton size="small" variant="tertiary" title="Redo (Ctrl/Cmd+Shift+Z)" aria-label="Redo" disabled={!drawings.canRedo} icon="↷" onClick={drawings.redo} />
          <input type="color" title="Warna" value={color} onChange={(e) => restyle({ color: e.target.value })} />
          <Dropdown label="Ketebalan" value={String(width)} options={[1, 2, 3, 4].map((n) => ({ value: String(n), label: String(n) }))} onChange={(v) => restyle({ width: Number(v) })} />
          <details className="menu side">
            <summary title="Daftar gambar">≡ {drawings.items.length}</summary>
            <div data-testid="drawing-list">
              {drawings.items.map((d) => (
                <div key={d.id} className={`row ${selected?.id === d.id ? 'active' : ''}`}>
                  <Button size="extra-small" variant={selected?.id === d.id ? 'primary' : 'secondary'} onClick={() => drawings.select(d.id)}>{TOOLS.find((t) => t.name === d.name)?.label.split(':')[0] ?? d.name}</Button>
                  <Button size="extra-small" variant="secondary" onClick={() => drawings.update(d.id, { visible: !d.visible })}>{d.visible ? 'Sembunyikan' : 'Tampilkan'}</Button>
                  <Button size="extra-small" variant="secondary" onClick={() => drawings.update(d.id, { lock: !d.lock })}>{d.lock ? 'Buka kunci' : 'Kunci'}</Button>
                  <Button size="extra-small" variant="secondary" buttonType="destructive" disabled={d.lock} onClick={() => drawings.remove(d.id)}>Hapus</Button>
                </div>
              ))}
            </div>
          </details>
        </aside>

        <main>
          {selected && (
            <div className="selection">
              <span>{TOOLS.find((t) => t.name === selected.name)?.label.split(':')[0]}</span>
              {selected.name === 'textNote' && <Input key={selected.id} size="small" aria-label="Isi teks" defaultValue={String(selected.extendData ?? '')} onKeyDown={(e) => e.key === 'Enter' && e.currentTarget.blur()} onBlur={(e) => drawings.update(selected.id, { extendData: e.target.value })} />}
              <Button size="extra-small" variant="secondary" onClick={() => drawings.update(selected.id, { lock: !selected.lock })}>{selected.lock ? 'Buka kunci' : 'Kunci'}</Button>
              <Button size="extra-small" variant="secondary" onClick={() => drawings.update(selected.id, { visible: false })}>Sembunyikan</Button>
              <Button size="extra-small" variant="secondary" buttonType="destructive" disabled={selected.lock} onClick={() => drawings.remove(selected.id)}>Hapus</Button>
            </div>
          )}
          <FloatingToolbar tool={tool} ready={drawings.ready} onPick={pickTool} onZoom={(scale) => controller?.zoom(scale)} />
          <div ref={container} data-testid="chart" className={`chart ${picking ? 'picking' : ''}`}
            onPointerDownCapture={(e) => { downPos.current = { x: e.clientX, y: e.clientY } }}
            onClickCapture={(e) => {
              if (!picking) return
              const d = downPos.current
              downPos.current = null
              // a drag (panning the chart) also ends in a click: only a still click picks the start candle
              if (d && Math.hypot(e.clientX - d.x, e.clientY - d.y) > 5) return
              const time = controller?.timestampAt(e.clientX)
              if (!time) return
              const box = e.currentTarget.getBoundingClientRect()
              setPending({ time, x: e.clientX - box.left, y: e.clientY - box.top })
            }} />
          {pending && (
            <div className="confirm" role="group" aria-label="Konfirmasi replay" style={{ left: Math.min(pending.x + 12, (container.current?.clientWidth ?? 400) - 260), top: pending.y + 12 }}>
              <span>Mulai replay dari {formatTime(pending.time)} UTC?</span>
              <Button size="extra-small" variant="primary" onClick={() => void startReplay(pending.time)}>Mulai</Button>
              <Button size="extra-small" variant="secondary" onClick={() => setPending(null)}>Batal</Button>
            </div>
          )}
        </main>
      </div>

      {showProjects && projectsEnabled && (
        <ProjectsPanel
          projects={projects}
          activeProjectId={activeProjectId}
          onSelectActive={setActiveProjectId}
          onChanged={() => void reloadProjects()}
          onOpenRun={(id) => {
            setShowBacktest(true); setShowPaper(false)
            void api.run(id).then(showRun).catch(fail)
          }}
          onClose={() => setShowProjects(false)}
        />
      )}
      {showBacktest && dataset && (
        <BacktestPanel
          dataset={dataset}
          timeframe={timeframe}
          day={day}
          run={run}
          onRun={showRun}
          onJump={jumpTo}
          onSimulate={(target, from) => void simulate(target, from)}
          projectsEnabled={projectsEnabled}
          projects={projects}
          activeProjectId={activeProjectId}
          onProjectsChanged={() => void reloadProjects()}
        />
      )}
      {showLab && dataset && <LabPanel dataset={dataset} onReplay={replayLab} onSealed={() => { exitReplay(); setLabRequest((n) => n + 1) }} />}
      {showPaper && <PaperPanel />}
      {showData && <ImportDialog datasets={datasets} onClose={() => setShowData(false)} onChanged={reloadDatasets} />}
    </div>
  )
}
