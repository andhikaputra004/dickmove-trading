/** Geometry for the small SVG charts: pure functions, so they can be tested without a browser. */
import type { MonteCarlo, RegimePoint, Run } from './api'

export const W = 1000
export const H = 100
export const PALETTE = ['#4e9af1', '#f0a030', '#5cc98a', '#d96aa7']

const scale = (low: number, high: number) => (value: number) => H - 2 - ((value - low) / (high - low || 1)) * (H - 4)
const finite = (values: (number | null | undefined)[]) => values.filter((v): v is number => v != null && Number.isFinite(v))

/** Monte Carlo equity percentile bands (p5-p95 and p25-p75) as closed polygons plus the median line. */
export function fanGeometry(paths: MonteCarlo['equity_paths']) {
  const n = paths.p50.length
  const all = Object.values(paths).flat()
  if (!n || !all.length) return null
  const low = Math.min(...all), high = Math.max(...all)
  const y = scale(low, high)
  const x = (i: number) => (i / Math.max(1, n - 1)) * W
  const line = (values: number[]) => values.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`)
  const band = (top: number[], bottom: number[]) => [...line(top), ...line(bottom).reverse()].join(' ')
  return { outer: band(paths.p95, paths.p5), inner: band(paths.p75, paths.p25), median: line(paths.p50).join(' '), low, high }
}

/** Every run as an index (100 = its starting capital) on one shared time axis. */
export function overlaySeries(runs: Run[]) {
  const lines = runs.map((r) => {
    const capital = Number(r.config?.capital) || 1
    return r.equity.map((e) => ({ time: e.timestamp, value: (e.equity / capital) * 100 }))
  })
  const times = lines.flat().map((p) => p.time)
  const values = finite(lines.flat().map((p) => p.value))
  if (!times.length) return null
  const t0 = times.reduce((a, b) => Math.min(a, b)), t1 = times.reduce((a, b) => Math.max(a, b))
  const low = values.reduce((a, b) => Math.min(a, b)), high = values.reduce((a, b) => Math.max(a, b))
  const y = scale(low, high)
  return {
    low, high, from: t0, to: t1,
    lines: lines.map((points, i) => ({ id: runs[i].id, color: PALETTE[i % PALETTE.length],
      points: points.map((p) => `${(((p.time - t0) / (t1 - t0 || 1)) * W).toFixed(1)},${y(p.value).toFixed(1)}`).join(' ') })),
  }
}

/** Regime score line (0..1), the enter/exit thresholds and the crowded stretches as rectangles. */
export function regimeGeometry(timeline: RegimePoint[], enter: number, exit: number) {
  const n = timeline.length
  if (!n) return null
  const x = (i: number) => (i / Math.max(1, n - 1)) * W
  const y = (v: number) => H - 2 - Math.min(1, Math.max(0, v)) * (H - 4)
  const points = timeline.flatMap((p, i) => (p.score == null ? [] : [`${x(i).toFixed(1)},${y(p.score).toFixed(1)}`]))
  const spans: { x: number; width: number }[] = []
  let begin = -1
  timeline.forEach((p, i) => {
    if (p.crowded && begin < 0) begin = i
    if (begin >= 0 && (!p.crowded || i === n - 1)) {
      const last = p.crowded ? i : i - 1
      spans.push({ x: x(begin), width: Math.max(1.5, x(last) - x(begin)) })
      begin = -1
    }
  })
  return { line: points.join(' '), enterY: y(enter), exitY: y(exit), spans }
}
