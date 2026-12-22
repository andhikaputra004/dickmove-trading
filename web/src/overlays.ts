import { registerOverlay, type OverlayFigure, type OverlayTemplate } from 'klinecharts'
import { describeMeasure, riskReward } from './measure'

const GREEN = '#26a69a'
const RED = '#ef5350'

const fill = (color: string) => ({ style: 'stroke_fill', color: `${color}33`, borderColor: color })
const box = (x1: number, y1: number, x2: number, y2: number) => ({
  coordinates: [{ x: x1, y: y1 }, { x: x2, y: y1 }, { x: x2, y: y2 }, { x: x1, y: y2 }],
})
const label = (x: number, y: number, text: string, color = '#d1d4dc'): OverlayFigure => ({
  type: 'text', attrs: { x, y, text, baseline: 'bottom' }, styles: { color: '#ffffff', backgroundColor: color === '#d1d4dc' ? '#363a45' : color },
})

const base = { needDefaultPointFigure: true, needDefaultXAxisFigure: true, needDefaultYAxisFigure: true }

const rect: OverlayTemplate = {
  ...base, name: 'rect', totalStep: 3,
  createPointFigures: ({ coordinates: [a, b] }) =>
    b ? [{ type: 'polygon', attrs: box(a.x, a.y, b.x, b.y), styles: { style: 'stroke_fill' } }] : [],
}

/** One click: a horizontal line from the point to the right edge of the chart. */
const rightRay: OverlayTemplate = {
  ...base, name: 'rightRay', totalStep: 2,
  createPointFigures: ({ coordinates: [a], bounding }) => [{ type: 'line', attrs: { coordinates: [{ x: a.x, y: a.y }, { x: bounding.width, y: a.y }] } }],
}

function position(side: 'long' | 'short'): OverlayTemplate {
  return {
    ...base, name: `${side}Position`, totalStep: 4,
    createPointFigures: ({ coordinates, overlay }) => {
      const [entry, stop, target] = coordinates
      if (!stop) return []
      const right = Math.max(stop.x, target?.x ?? 0, entry.x + 80)
      const figures: OverlayFigure[] = [{ type: 'polygon', attrs: box(entry.x, entry.y, right, stop.y), styles: fill(RED) }]
      if (!target) return figures
      figures.push({ type: 'polygon', attrs: box(entry.x, entry.y, right, target.y), styles: fill(GREEN) })
      const [e, s, t] = overlay.points.map((p) => p.value as number)
      const result = riskReward(side, e, s, t)
      const text = result ? `${side.toUpperCase()}  R:R 1:${result.ratio.toFixed(2)}` : 'Stop/target di sisi yang salah'
      figures.push(label(entry.x, entry.y, text))
      return figures
    },
  }
}

const textNote: OverlayTemplate = {
  ...base, name: 'textNote', totalStep: 2,
  createPointFigures: ({ coordinates: [a], overlay }) =>
    a ? [label(a.x, a.y, String(overlay.extendData || 'Catatan'), (overlay.styles?.line?.color as string | undefined) ?? undefined)] : [],
}

const measure: OverlayTemplate = {
  ...base, name: 'measure', totalStep: 3,
  createPointFigures: ({ coordinates: [a, b], overlay, chart }) => {
    if (!b) return []
    const [from, to] = overlay.points as { value: number; dataIndex: number; timestamp: number }[]
    const color = to.value >= from.value ? GREEN : RED
    const text = describeMeasure(from, to, chart.getSymbol()?.pricePrecision ?? 2)
    return [{ type: 'polygon', attrs: box(a.x, a.y, b.x, b.y), styles: fill(color) }, label(a.x, Math.min(a.y, b.y) - 4, text, color)]
  },
}

/** The line at the bahu kiri: one point, so it stays flat however it is dragged. */
function lsLine(side: 'up' | 'down'): OverlayTemplate<{ timeframe: string }> {
  return {
    ...base, name: side === 'up' ? 'lsUp' : 'lsDown', totalStep: 2,
    createPointFigures: ({ coordinates: [a], bounding, overlay }) => a ? [
      { type: 'line', attrs: { coordinates: [a, { x: bounding.width, y: a.y }] } },
      { type: 'text', attrs: { x: a.x - 4, y: a.y, align: 'right', baseline: 'middle', text: `bahu kiri ${overlay.extendData?.timeframe ?? ''}` }, styles: { color: '#d1d4dc', backgroundColor: 'transparent' } },
    ] : [],
  }
}

/** A computed LS box (or a note): from its first candle to the right edge, never editable. */
const lsBox: OverlayTemplate<{ text: string; color: string; ignored: boolean; main: boolean; thick?: boolean }> = {
  name: 'lsBox', totalStep: 3, needDefaultPointFigure: false,
  createPointFigures: ({ coordinates: [a, b], bounding, overlay }) => {
    const { text, color, ignored, main, thick } = overlay.extendData
    if (!a || a.x > bounding.width) return [] // not on screen yet: no floating label
    const tone = ignored ? '#868993' : color
    const tag: OverlayFigure = {
      type: 'text', ignoreEvent: true,
      attrs: main ? { x: a.x, y: b ? Math.min(a.y, b.y) - 2 : a.y - 2, text, baseline: 'bottom' } : { x: bounding.width - 4, y: (a.y + (b?.y ?? a.y)) / 2, text, align: 'right', baseline: 'middle' },
      styles: { color: '#ffffff', backgroundColor: tone, size: main ? 12 : 10 },
    }
    if (!b) return [tag]
    return [{
      type: 'polygon', ignoreEvent: true, attrs: box(a.x, a.y, Math.max(bounding.width, a.x + 40), b.y),
      styles: { style: 'stroke_fill', color: `${tone}${main ? '26' : '40'}`, borderColor: tone, borderSize: thick ? 3 : 1, borderStyle: ignored ? 'dashed' : 'solid', borderDashedValue: [6, 4] },
    }, tag]
  },
}

/** Entry and exit of one backtest trade. */
const tradeMark: OverlayTemplate<{ win: boolean; side: string; text: string }> = {
  name: 'tradeMark', totalStep: 3, needDefaultPointFigure: false,
  createPointFigures: ({ coordinates: [a, b], overlay }) => {
    if (!b) return []
    const { win, side, text } = overlay.extendData
    const up = side === 'long' ? 1 : -1
    return [
      { type: 'line', attrs: { coordinates: [a, b] }, styles: { style: 'dashed', color: win ? GREEN : RED } },
      { type: 'polygon', attrs: { coordinates: [a, { x: a.x - 6, y: a.y + 10 * up }, { x: a.x + 6, y: a.y + 10 * up }] }, styles: { style: 'fill', color: up > 0 ? '#2962ff' : '#ff9800' } },
      { type: 'circle', attrs: { x: b.x, y: b.y, r: 4 }, styles: { style: 'fill', color: win ? GREEN : RED } },
      { type: 'text', attrs: { x: b.x + 6, y: b.y, text, baseline: 'middle' }, styles: { color: win ? GREEN : RED, backgroundColor: 'transparent' } },
    ]
  },
}

/** The position a replayed backtest is holding: one point per level at the entry time, then the newest candle. */
const openTrade: OverlayTemplate<{ side: string; labels: string[] }> = {
  name: 'openTrade', totalStep: 5, needDefaultPointFigure: false,
  createPointFigures: ({ coordinates, overlay }) => {
    const { side, labels } = overlay.extendData
    if (coordinates.length <= labels.length) return []
    const entry = coordinates[0]
    const right = Math.max(coordinates[labels.length].x, entry.x + 60)
    const up = side === 'long' ? 1 : -1
    const colors: Record<string, string> = { ENTRY: '#2962ff', SL: RED, TP: GREEN }
    return [
      ...labels.flatMap((text, i): OverlayFigure[] => [
        { type: 'line', attrs: { coordinates: [{ x: entry.x, y: coordinates[i].y }, { x: right, y: coordinates[i].y }] }, styles: { style: 'solid', color: colors[text] } },
        { ...label(entry.x - 10, coordinates[i].y, text, colors[text]), attrs: { x: entry.x - 10, y: coordinates[i].y, text, align: 'right', baseline: 'middle' } },
      ]),
      { type: 'polygon', attrs: { coordinates: [entry, { x: entry.x - 6, y: entry.y + 10 * up }, { x: entry.x + 6, y: entry.y + 10 * up }] }, styles: { style: 'fill', color: up > 0 ? '#2962ff' : '#ff9800' } },
    ]
  },
}

export function registerCustomOverlays() {
  for (const template of [rect, rightRay, position('long'), position('short'), textNote, measure, tradeMark, openTrade, lsLine('up'), lsLine('down'), lsBox]) registerOverlay(template as OverlayTemplate)
}

export const LS_TOOLS = [{ name: 'lsUp', label: 'LS atas', icon: '' }, { name: 'lsDown', label: 'LS bawah', icon: '' }]

/** Tools shown in the floating toolbar, in order; the side toolbar lists the rest. */
export const FLOATING = ['longPosition', 'shortPosition', 'segment', 'rightRay', 'verticalRayLine', 'priceChannelLine', 'measure']

export const TOOLS: { name: string; label: string; icon: string }[] = [
  { name: 'segment', label: 'Trend line', icon: '╱' },
  { name: 'rayLine', label: 'Ray', icon: '↗' },
  { name: 'straightLine', label: 'Extended line', icon: '⤢' },
  { name: 'rightRay', label: 'Sinar horizontal', icon: '⟼' },
  { name: 'horizontalStraightLine', label: 'Garis horizontal', icon: '─' },
  { name: 'verticalRayLine', label: 'Sinar vertikal', icon: '↥' },
  { name: 'verticalStraightLine', label: 'Garis vertikal', icon: '│' },
  { name: 'rect', label: 'Rectangle', icon: '▭' },
  { name: 'priceChannelLine', label: 'Parallel channel', icon: '⫽' },
  { name: 'fibonacciLine', label: 'Fibonacci retracement', icon: 'Fib' },
  { name: 'longPosition', label: 'Posisi long: klik entry, stop, target', icon: 'L' },
  { name: 'shortPosition', label: 'Posisi short: klik entry, stop, target', icon: 'S' },
  { name: 'textNote', label: 'Teks', icon: 'T' },
  { name: 'measure', label: 'Ukur (tidak disimpan)', icon: '📏' },
  { name: 'brush', label: 'Brush', icon: '✎' },
]
