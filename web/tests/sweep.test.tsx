import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { SweepCell, SweepResult } from '../src/api'
import { SweepView } from '../src/Sweep'
import { MAX_SWEEP, gridSize, heatmapModel, parseValues, sweepWarnings } from '../src/sweepStats'

const cell = (x: number, y: number, sharpe: number | null, dsr: number | null = 0.99, extra: Partial<SweepCell> = {}): SweepCell => ({
  params: { fast: x, slow: y }, run_id: `r${x}-${y}`, error: null, dsr, psr: dsr,
  metrics: { trades: 9, net_profit: sharpe == null ? 0 : sharpe * 10, win_rate: 50, profit_factor: 1.1, max_drawdown_percent: 5 - (sharpe ?? 0), total_return_percent: 1, sharpe, sortino: null, calmar: null }, ...extra,
})
const result = (cells: SweepCell[], extra: Partial<SweepResult> = {}): SweepResult => ({
  study_id: 's', strategy: 'ma', research_mode: 'explore', grid_size: cells.length, max_combinations: 25, failed: 0, trials_before: 0, n_trials: cells.length,
  axes: [{ param: 'fast', values: [5, 10] }, { param: 'slow', values: [20, 40] }], cells, ...extra,
})
const plateau = result([cell(5, 20, 1.0), cell(5, 40, 1.1), cell(10, 20, 1.2), cell(10, 40, 1.3)])

describe('parseValues', () => {
  it('reads comma, semicolon and space separated numbers and drops repeats', () => expect(parseValues('5, 10;10 15.5')).toEqual({ values: [5, 10, 15.5], error: null }))
  it('rejects text, empty input and non-finite numbers', () => {
    expect(parseValues('5, abc').error).toMatch(/abc/)
    expect(parseValues('  ').error).toBeTruthy()
    expect(parseValues('1e999').error).toBeTruthy()
  })
})

describe('gridSize', () => {
  it('multiplies the axis sizes and treats a missing second axis as 1', () => {
    expect(gridSize([3, 4])).toBe(12)
    expect(gridSize([3])).toBe(3)
    expect(MAX_SWEEP).toBe(25)
  })
})

describe('heatmapModel', () => {
  it('lays out rows by the second axis and columns by the first, and marks the best cell for the metric', () => {
    const model = heatmapModel(plateau, 'sharpe')
    expect(model.cols).toEqual([5, 10]); expect(model.rows).toEqual([20, 40])
    expect(model.best).toEqual({ row: 1, col: 1 })
    expect(model.grid[0][0]?.value).toBe(1.0)
    expect([model.min, model.max]).toEqual([1.0, 1.3])
  })
  it('prefers the lowest drawdown, skips failed and missing cells, and has no best when nothing is usable', () => {
    expect(heatmapModel(plateau, 'max_drawdown_percent').best).toEqual({ row: 1, col: 1 }) // 5 - 1.3 is the lowest
    const gaps = result([cell(5, 20, null), cell(5, 40, 1, 0.9, { error: 'boom', metrics: null, run_id: null }), cell(10, 20, 2), cell(10, 40, null)])
    expect(heatmapModel(gaps, 'sharpe').best).toEqual({ row: 0, col: 1 })
    expect(heatmapModel(result([cell(5, 20, null)], { axes: [{ param: 'fast', values: [5] }, { param: 'slow', values: [20] }] }), 'sharpe').best).toBeNull()
  })
  it('handles a single axis as one row', () => {
    const one = result([cell(5, 0, 1), cell(10, 0, 2)], { axes: [{ param: 'fast', values: [5, 10] }] })
    const model = heatmapModel(one, 'sharpe')
    expect(model.rows).toEqual([null]); expect(model.best).toEqual({ row: 0, col: 1 })
  })
})

describe('sweepWarnings', () => {
  it('is quiet for a plateau with a high DSR', () => expect(sweepWarnings(plateau, 'sharpe')).toEqual([]))
  it('warns of overfitting when the best cell DSR is low, and when it is unavailable', () => {
    const low = result([cell(5, 20, 1), cell(10, 40, 2, 0.4)], { axes: [{ param: 'fast', values: [5, 10] }, { param: 'slow', values: [20, 40] }] })
    expect(sweepWarnings(low, 'sharpe').join()).toContain('DSR')
    const none = result([cell(5, 20, 2, null)])
    expect(sweepWarnings(none, 'sharpe').join()).toContain('DSR tidak tersedia')
  })
  it('warns of a single peak when the neighbours are far weaker, and of many trials', () => {
    const peak = result([cell(5, 20, 0.1), cell(5, 40, 0.1), cell(10, 20, 0.1), cell(10, 40, 2)])
    expect(sweepWarnings(peak, 'sharpe').join()).toMatch(/puncak tunggal/i)
    expect(sweepWarnings(result(plateau.cells, { n_trials: 40 }), 'sharpe').join()).toContain('40 percobaan')
  })
  it('reports failed cells', () => expect(sweepWarnings(result(plateau.cells, { failed: 2 }), 'sharpe').join()).toContain('2 kombinasi gagal'))
})

describe('SweepView', () => {
  it('renders a table heatmap with values, a starred best cell, the trial count and DSR of the best cell', () => {
    const html = renderToStaticMarkup(<SweepView result={plateau} metric="sharpe" onOpen={() => {}} />)
    expect(html).toContain('aria-label="Heatmap sweep"')
    expect(html.match(/data-testid="sweep-cell"/g)).toHaveLength(4)
    expect(html.match(/data-best="true"/g)).toHaveLength(1)
    expect(html).toContain('data-testid="sweep-trials">4')
    expect(html).toContain('data-testid="sweep-best-dsr">0.99')
  })
  it('shows the overfitting warning for a low DSR', () => {
    const html = renderToStaticMarkup(<SweepView result={result([cell(5, 20, 1, 0.3), cell(10, 40, 2, 0.3)])} metric="sharpe" onOpen={() => {}} />)
    expect(html).toContain('Peringatan overfitting')
  })
})
