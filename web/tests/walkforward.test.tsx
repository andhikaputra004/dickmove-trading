import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { WalkForwardFold, WalkForwardRun } from '../src/api'
import { WalkForwardView } from '../src/WalkForward'
import { degradation, detectLeakage, sharpeBars } from '../src/foldStats'

const m = (sharpe: number | null, net = 10) => ({ trades: 5, net_profit: net, win_rate: 50, profit_factor: 1.2, max_drawdown_percent: 3, total_return_percent: 1, sharpe })
const fold = (n: number, a: number, extra: Partial<WalkForwardFold> = {}): WalkForwardFold => ({
  fold: n, train_start: a, train_end: a + 70, test_start: a + 75, test_end: a + 100,
  train_start_time: a * 6e4, train_end_time: (a + 69) * 6e4, test_start_time: (a + 75) * 6e4, test_end_time: (a + 99) * 6e4,
  train: m(2), test: m(1), ...extra,
})
const run = (folds: WalkForwardFold[], embargo = 5): WalkForwardRun => ({
  id: 'wf1', kind: 'walk-forward', strategy: 'ma', symbol: 'EURUSD', timeframe: 'M1', start: 0, end: 1e7, n_folds: folds.length, train_ratio: 0.7,
  embargo_bars: embargo, folds, metrics: { trades: 10, net_profit: 20 } as never,
})

describe('detectLeakage', () => {
  it('is clean for properly embargoed folds', () => expect(detectLeakage([fold(1, 0), fold(2, 105)], 5)).toEqual([]))
  it('flags a train->test gap below the embargo and overlap', () => {
    expect(detectLeakage([fold(1, 0, { test_start: 72 })], 5)[0]).toContain('< embargo 5')
    expect(detectLeakage([fold(1, 0, { test_start: 60 })], 0).join()).toContain('tumpang tindih')
  })
  it('flags folds that follow too closely', () => expect(detectLeakage([fold(1, 0), fold(2, 101)], 5).join()).toContain('Fold 1→2'))
})

describe('degradation', () => {
  it('is the mean test over mean train Sharpe', () => expect(degradation([fold(1, 0), fold(2, 105)]).ratio).toBeCloseTo(0.5))
  it('is null when train Sharpe is not positive or missing', () => {
    expect(degradation([fold(1, 0, { train: m(-1) })]).ratio).toBeNull()
    expect(degradation([fold(1, 0, { train: m(null), test: m(null) })])).toEqual({ train: null, test: null, ratio: null })
  })
})

describe('sharpeBars', () => {
  it('draws a train and a test bar per fold and skips missing Sharpe', () => {
    expect(sharpeBars([fold(1, 0), fold(2, 105)])!.bars).toHaveLength(4)
    expect(sharpeBars([fold(1, 0, { test: m(null) })])!.bars).toHaveLength(1)
    expect(sharpeBars([fold(1, 0, { train: m(null), test: m(null) })])).toBeNull()
  })
})

describe('WalkForwardView', () => {
  it('shows a fold table, chart, degradation, CSV link and no warning when clean', () => {
    const html = renderToStaticMarkup(<WalkForwardView run={run([fold(1, 0), fold(2, 105)])} />)
    expect(html).toContain('aria-label="Hasil per fold"')
    expect(html).toContain('data-testid="wf-chart"')
    expect(html).toContain('data-testid="wf-degradation">0.50')
    expect(html).toContain('href="/api/runs/wf1/walk-forward.csv"')
    expect(html.match(/data-testid="wf-fold-row"/g)).toHaveLength(2)
    expect(html).not.toContain('Kebocoran batas')
  })
  it('warns about boundary leakage and low out-of-sample performance', () => {
    const html = renderToStaticMarkup(<WalkForwardView run={run([fold(1, 0, { test_start: 71 })])} />)
    expect(html).toContain('Kebocoran batas')
    expect(renderToStaticMarkup(<WalkForwardView run={run([fold(1, 0, { test: m(-1) })])} />)).toContain('Uji di luar sampel jauh lebih lemah')
  })
  it('notes the missing chart when no fold has a Sharpe', () => {
    const html = renderToStaticMarkup(<WalkForwardView run={run([fold(1, 0, { train: m(null), test: m(null) })])} />)
    expect(html).toContain('wf-no-sharpe')
    expect(html).not.toContain('wf-chart')
  })
  it('says so when there are no folds', () => expect(renderToStaticMarkup(<WalkForwardView run={run([])} />)).toContain('Tidak ada fold'))
})

