/** Pure helpers for the walk-forward view: leakage check, degradation ratio and bar-chart geometry. */
import type { WalkForwardFold } from './api'
import { H, W } from './charts'

/** Boundary problems in the folds (ends exclusive); empty means no leakage. Mirrors the server's own check. */
export function detectLeakage(folds: WalkForwardFold[], embargo: number): string[] {
  const problems: string[] = []
  for (const f of folds) {
    if (f.train_start >= f.train_end || f.test_start >= f.test_end) problems.push(`Fold ${f.fold}: rentang kosong`)
    if (f.test_start - f.train_end < embargo) problems.push(`Fold ${f.fold}: jarak latih→uji ${f.test_start - f.train_end} bar < embargo ${embargo}`)
    if (f.test_start < f.train_end) problems.push(`Fold ${f.fold}: data uji tumpang tindih dengan data latih`)
  }
  for (let i = 1; i < folds.length; i++) {
    const gap = folds[i].train_start - folds[i - 1].test_end
    if (gap < embargo) problems.push(`Fold ${folds[i - 1].fold}→${folds[i].fold}: jarak ${gap} bar < embargo ${embargo}`)
  }
  return problems
}

const finite = (v: number | null | undefined): v is number => v != null && Number.isFinite(v)
const mean = (values: number[]) => (values.length ? values.reduce((a, b) => a + b, 0) / values.length : null)

/** Mean test Sharpe over mean train Sharpe: near 1 = holds out of sample, near 0 or negative = overfit. null if undefined. */
export function degradation(folds: WalkForwardFold[]): { train: number | null; test: number | null; ratio: number | null } {
  const train = mean(folds.map((f) => f.train.sharpe).filter(finite))
  const test = mean(folds.map((f) => f.test.sharpe).filter(finite))
  const ratio = train != null && test != null && train > 0 ? test / train : null
  return { train, test, ratio }
}

/** Grouped bars per fold (train vs test Sharpe) around a zero line; folds without a Sharpe get no bar. */
export function sharpeBars(folds: WalkForwardFold[]) {
  const values = folds.flatMap((f) => [f.train.sharpe, f.test.sharpe]).filter(finite)
  if (!folds.length || !values.length) return null
  const low = Math.min(0, ...values), high = Math.max(0, ...values)
  const y = (v: number) => 2 + (1 - (v - low) / (high - low || 1)) * (H - 4)
  const zero = y(0)
  const slot = W / folds.length, width = slot * 0.3
  const bars = folds.flatMap((f, i) => (['train', 'test'] as const).flatMap((part, j) => {
    const v = f[part].sharpe
    if (!finite(v)) return []
    const top = Math.min(y(v), zero)
    return [{ fold: f.fold, part, value: v, x: i * slot + slot * 0.2 + j * (width + slot * 0.1), width, y: top, height: Math.max(0.5, Math.abs(y(v) - zero)) }]
  }))
  return { bars, zero, low, high }
}
