/** Pure helpers for the parameter sweep: value parsing, grid size, heatmap layout and overfitting warnings. */
import type { SweepCell, SweepResult } from './api'

/** must match MAX_SWEEP_COMBINATIONS on the server, which refuses a bigger grid anyway */
export const MAX_SWEEP = 25
export const DSR_OK = 0.95
const MANY_TRIALS = 30
const PEAK = 0.7

export const METRICS = [
  { key: 'sharpe', label: 'Sharpe (MTM harian)', lowerBetter: false }, { key: 'sortino', label: 'Sortino', lowerBetter: false },
  { key: 'calmar', label: 'Calmar', lowerBetter: false }, { key: 'net_profit', label: 'Net profit', lowerBetter: false },
  { key: 'profit_factor', label: 'Profit factor', lowerBetter: false }, { key: 'total_return_percent', label: 'Return %', lowerBetter: false },
  { key: 'win_rate', label: 'Win rate %', lowerBetter: false }, { key: 'max_drawdown_percent', label: 'Max drawdown % (kecil = baik)', lowerBetter: true },
] as const
export type MetricKey = (typeof METRICS)[number]['key']

/** "5, 10; 15" -> [5, 10, 15]; repeats are dropped, anything that is not a finite number is an error */
export function parseValues(text: string): { values: number[]; error: string | null } {
  const parts = text.split(/[\s,;]+/).filter(Boolean)
  if (!parts.length) return { values: [], error: 'Isi minimal satu nilai.' }
  const values: number[] = []
  for (const part of parts) {
    const value = Number(part)
    if (!Number.isFinite(value)) return { values: [], error: `Bukan angka: ${part}` }
    if (!values.includes(value)) values.push(value)
  }
  return { values, error: null }
}

export const gridSize = (sizes: number[]) => sizes.reduce((a, b) => a * b, 1)

const metricOf = (cell: SweepCell, key: MetricKey): number | null => {
  const value = cell.metrics?.[key]
  return value != null && Number.isFinite(value) ? value : null
}

export interface HeatCell { cell: SweepCell; value: number | null }
export interface Heatmap {
  cols: number[]; rows: (number | null)[]; grid: (HeatCell | null)[][]
  min: number; max: number; best: { row: number; col: number } | null; lowerBetter: boolean
}

/** First axis across (columns), second axis down (rows; one null row when there is a single axis). */
export function heatmapModel(result: SweepResult, key: MetricKey): Heatmap {
  const [x, y] = result.axes
  const cols = x.values, rows: (number | null)[] = y ? y.values : [null]
  const lowerBetter = METRICS.find((m) => m.key === key)!.lowerBetter
  const grid = rows.map((row) => cols.map((col) => {
    const cell = result.cells.find((c) => c.params[x.param] === col && (y == null || c.params[y.param] === row))
    return cell ? { cell, value: metricOf(cell, key) } : null
  }))
  const values = grid.flat().flatMap((c) => (c && c.value != null ? [c.value] : []))
  let best: Heatmap['best'] = null
  grid.forEach((line, r) => line.forEach((c, i) => {
    if (c?.value == null) return
    const top = best && grid[best.row][best.col]!.value!
    if (top == null || (lowerBetter ? c.value < top : c.value > top)) best = { row: r, col: i }
  }))
  return { cols, rows, grid, min: values.length ? Math.min(...values) : 0, max: values.length ? Math.max(...values) : 0, best, lowerBetter }
}

/** 0 = worst, 1 = best colour position for a value */
export const position = (map: Heatmap, value: number) => {
  const t = map.max === map.min ? 0.5 : (value - map.min) / (map.max - map.min)
  return map.lowerBetter ? 1 - t : t
}

const fixed = (v: number) => v.toFixed(2)

/** Warnings about how far the best cell can be trusted; empty means nothing to flag. */
export function sweepWarnings(result: SweepResult, key: MetricKey): string[] {
  const out: string[] = []
  if (result.failed) out.push(`${result.failed} kombinasi gagal dijalankan dan tidak masuk heatmap.`)
  const map = heatmapModel(result, key)
  if (!map.best) return out
  const best = map.grid[map.best.row][map.best.col]!
  if (best.cell.dsr == null) out.push('DSR tidak tersedia untuk sel terbaik (terlalu sedikit hari bertransaksi): jangan anggap hasil ini terbukti.')
  else if (best.cell.dsr < DSR_OK) out.push(`DSR sel terbaik ${fixed(best.cell.dsr)} < ${DSR_OK} setelah ${result.n_trials} percobaan: kemungkinan hasil kebetulan (overfitting).`)
  if (result.n_trials >= MANY_TRIALS) out.push(`Study ini sudah ${result.n_trials} percobaan: Sharpe tertinggi yang kebetulan makin mudah didapat.`)
  const neighbours = [[-1, 0], [1, 0], [0, -1], [0, 1]].flatMap(([dr, dc]) => map.grid[map.best!.row + dr]?.[map.best!.col + dc]?.value ?? [])
  const range = map.max - map.min
  if (neighbours.length && range > 0) {
    const mean = neighbours.reduce((a, b) => a + b, 0) / neighbours.length
    const gap = map.lowerBetter ? mean - best.value! : best.value! - mean
    if (gap / range > PEAK) out.push('Puncak tunggal: sel tetangga jauh lebih lemah, bukan dataran stabil. Parameter ini rapuh.')
  }
  return out
}
