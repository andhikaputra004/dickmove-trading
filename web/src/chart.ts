import { dispose, init, registerIndicator, type Chart, type KLineData, type Overlay, type OverlayEvent, type Period } from 'klinecharts'
import { api, type Candle, type Day, type IndicatorResult, type Trade } from './api'
import { effectiveMagnet, keepTimes, type Drawing, type Magnet } from './drawings'
import { stopAt } from './simulation'
import { registerCustomOverlays } from './overlays'
import type { LsShape } from './ls'

registerCustomOverlays()

export const TIMEFRAMES: Record<string, { seconds: number; period: Period }> = {
  M1: { seconds: 60, period: { type: 'minute', span: 1 } },
  M5: { seconds: 300, period: { type: 'minute', span: 5 } },
  M15: { seconds: 900, period: { type: 'minute', span: 15 } },
  M30: { seconds: 1800, period: { type: 'minute', span: 30 } },
  H1: { seconds: 3600, period: { type: 'hour', span: 1 } },
  H4: { seconds: 14400, period: { type: 'hour', span: 4 } },
  D1: { seconds: 86400, period: { type: 'day', span: 1 } },
  W1: { seconds: 604800, period: { type: 'week', span: 1 } },
}

export const BUILTIN_INDICATORS = ['MA', 'EMA', 'VOL', 'RSI', 'MACD']
const ON_CANDLES = ['MA', 'EMA']
const PAGE = 1000
const MAX_TRADE_MARKS = 500

export interface View extends Day {
  datasetId: string
  symbol: string
  timeframe: string
  /** replay position; null when not replaying */
  cursor: number | null
  /** jump to this moment in history */
  anchor: number | null
}

export interface ChartEvents {
  onError: (error: Error) => void
  onData: () => void
}

export interface DrawingEvents {
  onDrawn: (drawing: Drawing) => void
  onMoved: (id: string, points: Drawing['points']) => void
  onSelect: (id: string | null) => void
}

export type { Magnet }

const pointsOf = (overlay: Overlay) => overlay.points.map(({ timestamp, value }) => ({ timestamp: timestamp ?? null, value: value ?? null }))
const overlayPoints = (points: Drawing['points']) =>
  points.map((p) => ({ ...(p.timestamp != null && { timestamp: p.timestamp }), ...(p.value != null && { value: p.value }) }))

export function precisionOf(candles: Candle[]) {
  let digits = 2
  for (const { close } of candles.slice(-200)) {
    const text = String(close)
    const dot = text.indexOf('.')
    if (dot >= 0) digits = Math.max(digits, Math.min(5, text.length - dot - 1))
  }
  return digits
}

const scriptValues = new Map<string, Map<number, Record<string, number>>>()

export class ChartController {
  readonly chart: Chart
  private view: View | null = null
  private generation = 0
  private push: ((bar: KLineData) => void) | null = null
  private pending: string | null = null
  private builtins = new Map<string, string>()
  private scripts = new Map<string, { id: string | null; version: number }>()
  private trades: Trade[] = []
  magnet: Magnet = 'normal'
  private held = false
  private drawingEvents: DrawingEvents | null = null
  private drawings: Drawing[] = []
  private reachedBack = false

  constructor(private container: HTMLElement, private events: ChartEvents) {
    this.chart = init(container, { styles: 'dark', timezone: 'Etc/UTC' })!
    this.chart.setDataLoader({
      getBars: async ({ type, timestamp, callback }) => {
        const view = this.view
        if (!view) return callback([], false)
        // Every full (re)load supersedes whatever is still in flight. The library decides how many it starts.
        if (type === 'init') this.generation++
        const generation = this.generation
        const seconds = TIMEFRAMES[view.timeframe].seconds
        const replaying = view.cursor !== null
        try {
          const page = await api.candles(view.datasetId, {
            timeframe: view.timeframe, day_tz: view.day_tz, day_hour: view.day_hour, limit: PAGE, until: view.cursor,
            since: type === 'init' && view.anchor === null ? this.oldestPoint() ?? undefined : undefined,
            before: type === 'forward' ? timestamp! : type === 'init' && view.anchor !== null ? view.anchor + 200 * seconds * 1000 : undefined,
            after: type === 'backward' ? timestamp! : undefined,
          })
          if (generation !== this.generation) return
          callback(page.candles, { forward: page.has_older, backward: !replaying && page.has_newer })
          if (type === 'init' && view.anchor !== null) this.chart.scrollToTimestamp(view.anchor)
          this.guardDrawings()
          this.renderTrades()
          this.events.onData()
          if (type === 'init') this.reachBack()
        } catch (error) {
          if (generation !== this.generation) return
          callback([], false)
          this.events.onError(error as Error)
        }
      },
      subscribeBar: ({ callback }) => { this.push = callback },
      unsubscribeBar: () => { this.push = null },
    })
  }

  destroy() {
    this.generation++
    dispose(this.container)
  }

  show(view: View, precision: number) {
    this.reachedBack = false
    this.view = view
    // Values computed for the previous view must not stay on screen: they may include the future of a replay.
    for (const [name, script] of this.scripts) {
      scriptValues.get(`py:${name}`)?.clear()
      if (script.id) this.chart.overrideIndicator({ id: script.id, name: `py:${name}`, extendData: ++script.version })
    }
    // setSymbol always reloads; setPeriod only when the period differs.
    this.chart.setSymbol({ ticker: view.symbol, pricePrecision: precision, volumePrecision: 0 })
    this.chart.setPeriod(TIMEFRAMES[view.timeframe].period)
  }

  /** Move the replay cursor without reloading: update the open candle and append new ones. */
  advance(view: View, cursor: number, candles: Candle[]) {
    view.cursor = cursor
    if (this.view !== view) return // a reload is being prepared and will start from the new cursor
    if (!this.push) return this.chart.resetData() // still loading: load again up to the new cursor
    for (const candle of candles) this.push({ ...candle })
    this.renderTrades()
    this.events.onData()
  }

  /** Close of the newest candle the chart holds, unless that candle lies after `until`. */
  lastClose(until: number) {
    const data = this.chart.getDataList()
    const newest = data[data.length - 1]
    return newest && newest.timestamp <= until ? newest.close : null
  }

  range() {
    const data = this.chart.getDataList()
    return data.length ? { first: data[0].timestamp, last: data[data.length - 1].timestamp } : null
  }

  /** Newest candle currently in view. */
  visibleLast() {
    const data = this.chart.getDataList()
    return data[Math.min(data.length, this.chart.getVisibleRange().to) - 1]?.timestamp ?? null
  }

  /** Candle timestamp under a horizontal pixel position inside the container. */
  timestampAt(clientX: number) {
    const x = clientX - this.container.getBoundingClientRect().left
    const [point] = this.chart.convertFromPixel([{ x }], { paneId: 'candle_pane' }) as { dataIndex?: number }[]
    const data = this.chart.getDataList()
    const index = Math.max(0, Math.min(data.length - 1, point.dataIndex ?? data.length - 1))
    return data[index]?.timestamp ?? null
  }

  // indicators

  toggleBuiltin(name: string, on: boolean) {
    const id = this.builtins.get(name)
    if (!on && id) {
      this.chart.removeIndicator({ id })
      this.builtins.delete(name)
    } else if (on && !id) {
      const created = ON_CANDLES.includes(name)
        ? this.chart.createIndicator({ name, paneId: 'candle_pane' }, true)
        : this.chart.createIndicator({ name })
      if (created) this.builtins.set(name, created)
    }
  }

  setScript(name: string, result: IndicatorResult) {
    const key = `py:${name}`
    const keys = Object.keys(result.series)
    const values = new Map<number, Record<string, number>>()
    result.timestamps.forEach((timestamp, index) => {
      const row: Record<string, number> = {}
      for (const series of keys) {
        const value = result.series[series][index]
        if (value !== null) row[series] = value
      }
      values.set(timestamp, row)
    })
    scriptValues.set(key, values)
    const current = this.scripts.get(name)
    if (current?.id) {
      current.version++
      this.chart.overrideIndicator({ id: current.id, name: key, extendData: current.version })
      return
    }
    const main = result.pane === 'main'
    registerIndicator({
      name: key, shortName: name, series: main ? 'price' : 'normal', precision: this.chart.getSymbol()?.pricePrecision ?? 2,
      figures: keys.map((series) => ({ key: series, title: `${series}: `, type: 'line' })),
      shouldUpdate: (previous, next) => previous.extendData !== next.extendData,
      calc: (data) => data.map((bar) => scriptValues.get(key)?.get(bar.timestamp) ?? {}),
    })
    const create = { name: key, extendData: 0, ...(main && { paneId: 'candle_pane' }) }
    this.scripts.set(name, { id: this.chart.createIndicator(create, main), version: 0 })
  }

  removeScript(name: string) {
    const current = this.scripts.get(name)
    if (current?.id) this.chart.removeIndicator({ id: current.id })
    this.scripts.delete(name)
  }

  // drawings

  private overlayEvents() {
    const keep = (event: OverlayEvent<unknown>) => (event as { preventDefault?: () => void }).preventDefault?.()
    return {
      onSelected: (event: OverlayEvent<unknown>) => this.drawingEvents?.onSelect(event.overlay.id),
      onDeselected: () => this.drawingEvents?.onSelect(null),
      // The library deletes on right click by default; deleting goes through the toolbar so it can be undone.
      onRightClick: keep,
      onPressedMoveEnd: (event: OverlayEvent<unknown>) => this.moved(event.overlay),
    }
  }

  /** Earliest time any drawing refers to, so the first page can reach back to it. */
  private oldestPoint() {
    const times = this.drawings.flatMap((d) => d.points.map((p) => p.timestamp)).filter((t): t is number => t != null)
    return times.length ? Math.min(...times) : null
  }

  /** Reload once per view if a drawing is older than the first page (data and drawings arrive in any order). */
  private reachBack() {
    const first = this.range()?.first
    const oldest = this.oldestPoint()
    if (!this.view || this.view.anchor !== null || this.reachedBack || first === undefined || oldest === null || oldest >= first) return
    this.reachedBack = true
    this.chart.resetData()
  }

  /** Drawings reaching before the loaded history are shown but locked: moving them would save wrong times. */
  private guardDrawings() {
    const first = this.range()?.first
    if (first === undefined) return
    for (const drawing of this.drawings) {
      const outside = drawing.points.some((p) => p.timestamp != null && p.timestamp < first)
      this.chart.overrideOverlay({ id: drawing.id, lock: drawing.lock || outside })
    }
  }

  private snap = (timestamp: number) => {
    const filter = { paneId: 'candle_pane' }
    const pixel = this.chart.convertToPixel({ timestamp, value: 0 }, filter) as { x: number }
    const [point] = this.chart.convertFromPixel([{ x: pixel.x }], filter) as { timestamp: number }[]
    return point.timestamp
  }

  private moved(overlay: Overlay) {
    const before = this.drawings.find((d) => d.id === overlay.id)?.points ?? []
    // brush strokes are stored with sub-candle precision already
    const after = overlay.name === 'brush' ? pointsOf(overlay) : keepTimes(before, pointsOf(overlay), this.snap)
    this.drawings = this.drawings.map((d) => (d.id === overlay.id ? { ...d, points: after } : d))
    this.drawingEvents?.onMoved(overlay.id, after)
  }

  renderDrawings(drawings: Drawing[], events: DrawingEvents) {
    this.drawingEvents = events
    this.drawings = drawings
    this.reachBack()
    this.cancelDrawing()
    this.chart.removeOverlay({ groupId: 'user' })
    for (const drawing of drawings) {
      this.chart.createOverlay({
        id: drawing.id, name: drawing.name, groupId: 'user', points: overlayPoints(drawing.points), lock: drawing.lock,
        visible: drawing.visible, mode: effectiveMagnet(this.magnet, this.held), extendData: drawing.extendData, ...(drawing.styles && { styles: drawing.styles }),
        ...this.overlayEvents(),
      })
    }
    this.guardDrawings()
  }

  /** Let the user place a new drawing. Measurements are temporary and never reported. */
  startDrawing(name: string, extendData: unknown, styles: Drawing['styles'], done: () => void) {
    this.cancelDrawing()
    this.chart.removeOverlay({ groupId: 'measure' })
    const temporary = name === 'measure'
    const id = crypto.randomUUID()
    this.pending = id
    this.chart.createOverlay({
      id, name, groupId: temporary ? 'measure' : 'user', mode: effectiveMagnet(this.magnet, this.held), extendData, ...(styles && { styles }),
      ...(!temporary && this.overlayEvents()),
      onDrawEnd: (event: OverlayEvent<unknown>) => {
        this.pending = null
        if (!temporary) {
          const drawing = { id, name, points: pointsOf(event.overlay), lock: false, visible: true, styles, extendData }
          this.drawings = [...this.drawings, drawing]
          this.drawingEvents?.onDrawn(drawing)
        }
        done()
      },
    })
  }

  cancelDrawing() {
    if (this.pending) this.chart.removeOverlay({ id: this.pending })
    this.pending = null
  }

  clearMeasure() {
    this.chart.removeOverlay({ groupId: 'measure' })
  }

  /** Zoom the time axis; above 1 shows fewer, wider bars. */
  zoom(scale: number) {
    this.chart.zoomAtCoordinate(scale, undefined, 120)
  }

  setMagnet(magnet: Magnet) {
    this.magnet = magnet
    this.applyMagnet()
  }

  /** Hold Ctrl/Cmd for a temporary strong magnet: points snap to the nearest open/high/low/close. */
  holdMagnet(on: boolean) {
    if (this.held === on) return
    this.held = on
    this.applyMagnet()
  }

  private applyMagnet() {
    const mode = effectiveMagnet(this.magnet, this.held)
    const ids = [...this.chart.getOverlays({ groupId: 'user' }), ...this.chart.getOverlays({ groupId: 'measure' })].map((o) => o.id)
    if (this.pending && !ids.includes(this.pending)) ids.push(this.pending)
    for (const id of ids) this.chart.overrideOverlay({ id, mode })
  }

  // LS boxes

  private hidden: string[] = []

  /** Hide these drawings on this view without changing what is saved; others get their own visibility back. */
  hideLines(ids: string[]) {
    for (const id of new Set([...this.hidden, ...ids])) {
      const own = this.drawings.find((d) => d.id === id)?.visible ?? true
      this.chart.overrideOverlay({ id, visible: own && !ids.includes(id) })
    }
    this.hidden = ids
  }

  setLs(shapes: LsShape[]) {
    this.chart.removeOverlay({ groupId: 'ls' })
    for (const shape of shapes) {
      this.chart.createOverlay({
        name: 'lsBox', groupId: 'ls', lock: true,
        points: [shape.top, ...(shape.bottom === null ? [] : [shape.bottom])].map((value) => ({ timestamp: shape.time, value })),
        extendData: { text: shape.text, color: shape.color, ignored: shape.ignored, main: shape.main, thick: shape.thick },
      })
    }
  }

  // backtest trades

  setTrades(trades: Trade[]) {
    this.trades = trades
    this.renderTrades()
  }

  /** During a replay: the position held at the cursor, without anything about how it ends. */
  private renderOpenTrade(cursor: number, last: number) {
    const trade = this.trades.find((t) => t.entry_time <= cursor && cursor < t.exit_time)
    if (!trade) return
    const stop = stopAt(trade, cursor)
    const levels = [trade.entry_price, stop, trade.tp]
    this.chart.createOverlay({
      name: 'openTrade', groupId: 'trades', lock: true,
      points: levels.flatMap((value) => (value === null ? [] : [{ timestamp: trade.entry_time, value }])).concat({ timestamp: last, value: trade.entry_price }),
      extendData: { side: trade.side, labels: ['ENTRY', ...(stop === null ? [] : ['SL']), ...(trade.tp === null ? [] : ['TP'])] },
    })
  }

  /** Marks only for trades inside the loaded candles (and never beyond the replay position). */
  private renderTrades() {
    this.chart.removeOverlay({ groupId: 'trades' })
    const range = this.range()
    if (!range || !this.view) return
    const until = this.view.cursor ?? Infinity
    const end = range.last + TIMEFRAMES[this.view.timeframe].seconds * 1000
    const visible = this.trades.filter((t) => t.exit_time >= range.first && t.entry_time < end && t.exit_time <= until)
    for (const trade of visible.slice(-MAX_TRADE_MARKS)) {
      this.chart.createOverlay({
        name: 'tradeMark', groupId: 'trades', lock: true,
        points: [{ timestamp: trade.entry_time, value: trade.entry_price }, { timestamp: trade.exit_time, value: trade.exit_price }],
        extendData: { win: trade.pnl > 0, side: trade.side, text: `${trade.pnl > 0 ? '+' : ''}${trade.pnl.toFixed(2)}` },
      })
    }
    if (this.view.cursor !== null) this.renderOpenTrade(this.view.cursor, range.last)
  }
}
