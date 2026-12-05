import { useEffect, useRef, useState } from 'react'
import { api, type Dataset, type Day, type Run } from './api'
import { BacktestPanel } from './BacktestPanel'
import { BUILTIN_INDICATORS, ChartController, precisionOf, TIMEFRAMES, type Magnet, type View } from './chart'
import { formatTime, parseUtc } from './format'
import { restyled, styleFor } from './drawings'
import { ImportDialog } from './ImportDialog'
import { TOOLS } from './overlays'
import { ParamsForm } from './ParamsForm'
import { ReplayController } from './replay'
import { useDrawings } from './useDrawings'
import { useScriptIndicators } from './useScriptIndicators'

const DAY_ZONES: [string, string][] = [['America/New_York', 'New York'], ['UTC', 'UTC'], ['Asia/Jakarta', 'WIB'], ['Europe/London', 'London'], ['Etc/GMT-2', 'GMT+2'], ['Etc/GMT-3', 'GMT+3']]
const DEFAULT_DAY: Day = { day_tz: 'America/New_York', day_hour: 17 }
const SPEEDS = [0.5, 1, 2, 5, 10]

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
  const [builtins, setBuiltins] = useState<string[]>(() => stored('indicators', ['VOL']))
  const [run, setRun] = useState<Run | null>(null)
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

  useEffect(() => {
    localStorage.setItem('dataset', JSON.stringify(datasetId))
    localStorage.setItem('timeframe', JSON.stringify(timeframe))
    localStorage.setItem('dayBoundary', JSON.stringify(day))
    localStorage.setItem('indicators', JSON.stringify(builtins))
  }, [datasetId, timeframe, day, builtins])

  // a different symbol ends the replay; a different timeframe keeps its position
  useEffect(() => { replay.exit(); setPicking(false); setAnchor(null) }, [datasetId])
  useEffect(() => { if (dataset && !timeframes.includes(timeframe)) setTimeframe(timeframes[0]) }, [dataset?.id])

  async function load() {
    if (!controller || !dataset || !timeframes.includes(timeframe)) return
    const next: View = { datasetId: dataset.id, symbol: dataset.symbol, timeframe, cursor: replay.cursor, anchor: replay.cursor === null ? anchor : null, ...day }
    view.current = next
    try {
      const sample = await api.candles(dataset.id, { timeframe, limit: 200, until: next.cursor, ...day })
      if (view.current !== next) return
      next.cursor = replay.cursor
      setError('')
      controller.show(next, precisionOf(sample.candles))
    } catch (e) { fail(e as Error) }
  }
  useEffect(() => { replay.interrupt(); void load() }, [controller, dataset?.id, timeframe, day.day_tz, day.day_hour, anchor])

  useEffect(() => { BUILTIN_INDICATORS.forEach((name) => controller?.toggleBuiltin(name, builtins.includes(name))) }, [controller, builtins])
  useEffect(() => { controller?.setTrades(run && run.dataset_id === datasetId ? run.trades : []) }, [controller, run, datasetId])

  async function startReplay(timestamp: number) {
    const current = view.current
    if (!current) return
    setPicking(false)
    try {
      const first = await api.step(current.datasetId, { cursor: timestamp - 1, timeframe: current.timeframe, interval: current.timeframe, day_tz: current.day_tz, day_hour: current.day_hour })
      replay.start(first.cursor)
      void load()
    } catch (e) { fail(e as Error) }
  }

  function exitReplay() {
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
      if ((event.target as HTMLElement).closest('input, select, textarea')) return
      const mod = event.metaKey || event.ctrlKey
      if (event.key === 'Escape') { pickTool(null); setPicking(false) }
      else if ((event.key === 'Delete' || event.key === 'Backspace') && drawings.selected) drawings.remove(drawings.selected.id)
      else if (mod && event.key.toLowerCase() === 'z') { event.preventDefault(); if (event.shiftKey) drawings.redo(); else drawings.undo() }
      else if (mod && event.key.toLowerCase() === 'y') { event.preventDefault(); drawings.redo() }
      else if (event.shiftKey && event.key === 'ArrowRight') void replay.step()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  function jumpTo(target: Run, time: number) {
    if (replay.cursor !== null) replay.exit()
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
  const selected = drawings.selected

  return (
    <div className="app">
      <nav className="topbar">
        <select aria-label="Dataset" value={datasetId} onChange={(e) => setDatasetId(e.target.value)}>
          {!datasets.length && <option value="">(belum ada data)</option>}
          {datasets.map((d) => <option key={d.id} value={d.id}>{d.symbol}</option>)}
        </select>
        <button onClick={() => setShowData(true)}>Data</button>
        <span className="group">{timeframes.map((t) => <button key={t} className={t === timeframe ? 'active' : ''} onClick={() => setTimeframe(t)}>{t}</button>)}</span>
        <label className="inline">Hari mulai
          <select aria-label="Jam batas hari" value={day.day_hour} onChange={(e) => setDay({ ...day, day_hour: Number(e.target.value) })}>
            {Array.from({ length: 24 }, (_, h) => <option key={h} value={h}>{String(h).padStart(2, '0')}:00</option>)}
          </select>
          <select aria-label="Zona batas hari" value={day.day_tz} onChange={(e) => setDay({ ...day, day_tz: e.target.value })}>
            {DAY_ZONES.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
          </select>
        </label>
        <details className="menu">
          <summary>Indikator</summary>
          <div>
            {BUILTIN_INDICATORS.map((name) => (
              <label key={name}><input type="checkbox" checked={builtins.includes(name)} onChange={(e) => setBuiltins(e.target.checked ? [...builtins, name] : builtins.filter((n) => n !== name))} />{name}</label>
            ))}
            <hr />
            <b>Python</b> <button onClick={scripts.reload}>Muat ulang</button>
            {scripts.available.map((info) => {
              const on = scripts.active.find((s) => s.name === info.name)
              return (
                <div key={info.name}>
                  <label><input type="checkbox" checked={!!on} onChange={(e) => (e.target.checked ? scripts.add(info) : scripts.remove(info.name))} />{info.name}</label>
                  {info.error && <p className="error">{info.error}</p>}
                  {on && <div className="params"><ParamsForm values={on.params} onChange={(p) => scripts.setParams(info.name, p)} /></div>}
                </div>
              )
            })}
          </div>
        </details>
        <label className="inline">Ke tanggal<input type="datetime-local" disabled={replaying} onChange={(e) => { const time = parseUtc(e.target.value); if (!time || time > 0) setAnchor(time) }} /></label>
        <span className="group replay">
          {!replaying && <button className={picking ? 'active' : ''} disabled={!dataset} onClick={() => setPicking(!picking)}>{picking ? 'Klik candle awal…' : 'Replay'}</button>}
          {replaying && (
            <>
              <button onClick={() => (replay.playing ? replay.pause() : replay.play())} disabled={replay.atEnd}>{replay.playing ? 'Pause' : 'Play'}</button>
              <button onClick={() => void replay.step()} disabled={replay.atEnd} title="Shift + →">Step</button>
              <select aria-label="Kecepatan" value={replay.speed} onChange={(e) => { replay.speed = Number(e.target.value); setReplayVersion((v) => v + 1) }}>
                {SPEEDS.map((s) => <option key={s} value={s}>{s}×/detik</option>)}
              </select>
              <select aria-label="Langkah" value={interval} onChange={(e) => setStepInterval(e.target.value)}>
                <option value="chart">per candle chart</option>
                {timeframes.filter((t) => TIMEFRAMES[t].seconds < TIMEFRAMES[timeframe].seconds).map((t) => <option key={t} value={t}>per {t}</option>)}
              </select>
              <span data-testid="cursor">{formatTime(replay.cursor!)} UTC{replay.atEnd ? ' (akhir data)' : ''}</span>
              <button onClick={exitReplay}>Keluar replay</button>
            </>
          )}
        </span>
        <button className={showBacktest ? 'active' : ''} onClick={() => setShowBacktest(!showBacktest)}>Backtest</button>
      </nav>

      {(error || scripts.error) && <pre className="error banner" role="alert">{error || scripts.error}<button onClick={() => setError('')}>×</button></pre>}

      <div className="workspace">
        <aside className="tools" aria-label="Alat gambar">
          <button className={tool === null ? 'active' : ''} title="Kursor (Esc)" onClick={() => pickTool(null)}>↖</button>
          {TOOLS.map((t) => <button key={t.name} className={tool === t.name ? 'active' : ''} title={t.label} aria-label={t.label} disabled={!drawings.ready} onClick={() => pickTool(t.name)}>{t.icon}</button>)}
          <hr />
          <button className={magnet !== 'normal' ? 'active' : ''} title={`Magnet: ${magnet}`} aria-label="Magnet" onClick={() => {
            const next: Magnet = magnet === 'normal' ? 'weak_magnet' : magnet === 'weak_magnet' ? 'strong_magnet' : 'normal'
            setMagnet(next); controller?.setMagnet(next)
          }}>{magnet === 'strong_magnet' ? '🧲+' : '🧲'}</button>
          <button title="Undo (Ctrl/Cmd+Z)" aria-label="Undo" disabled={!drawings.canUndo} onClick={drawings.undo}>↶</button>
          <button title="Redo (Ctrl/Cmd+Shift+Z)" aria-label="Redo" disabled={!drawings.canRedo} onClick={drawings.redo}>↷</button>
          <input type="color" title="Warna" value={color} onChange={(e) => restyle({ color: e.target.value })} />
          <select title="Ketebalan" value={width} onChange={(e) => restyle({ width: Number(e.target.value) })}>{[1, 2, 3, 4].map((n) => <option key={n}>{n}</option>)}</select>
          <details className="menu side">
            <summary title="Daftar gambar">≡ {drawings.items.length}</summary>
            <div data-testid="drawing-list">
              {drawings.items.map((d) => (
                <div key={d.id} className={`row ${selected?.id === d.id ? 'active' : ''}`}>
                  <button onClick={() => drawings.select(d.id)}>{TOOLS.find((t) => t.name === d.name)?.label.split(':')[0] ?? d.name}</button>
                  <button onClick={() => drawings.update(d.id, { visible: !d.visible })}>{d.visible ? 'Sembunyikan' : 'Tampilkan'}</button>
                  <button onClick={() => drawings.update(d.id, { lock: !d.lock })}>{d.lock ? 'Buka kunci' : 'Kunci'}</button>
                  <button disabled={d.lock} onClick={() => drawings.remove(d.id)}>Hapus</button>
                </div>
              ))}
            </div>
          </details>
        </aside>

        <main>
          {selected && (
            <div className="selection">
              <span>{TOOLS.find((t) => t.name === selected.name)?.label.split(':')[0]}</span>
              {selected.name === 'textNote' && <input key={selected.id} aria-label="Isi teks" defaultValue={String(selected.extendData ?? '')} onKeyDown={(e) => e.key === 'Enter' && e.currentTarget.blur()} onBlur={(e) => drawings.update(selected.id, { extendData: e.target.value })} />}
              <button onClick={() => drawings.update(selected.id, { lock: !selected.lock })}>{selected.lock ? 'Buka kunci' : 'Kunci'}</button>
              <button onClick={() => drawings.update(selected.id, { visible: false })}>Sembunyikan</button>
              <button disabled={selected.lock} onClick={() => drawings.remove(selected.id)}>Hapus</button>
            </div>
          )}
          <div ref={container} data-testid="chart" className={`chart ${picking ? 'picking' : ''}`}
            onClickCapture={(e) => { if (picking) { const time = controller?.timestampAt(e.clientX); if (time) void startReplay(time) } }} />
        </main>
      </div>

      {showBacktest && dataset && <BacktestPanel dataset={dataset} timeframe={timeframe} day={day} run={run} onRun={setRun} onJump={jumpTo} />}
      {showData && <ImportDialog datasets={datasets} onClose={() => setShowData(false)} onChanged={reloadDatasets} />}
    </div>
  )
}
