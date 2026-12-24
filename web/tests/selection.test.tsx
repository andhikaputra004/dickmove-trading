import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { SelectionStudy } from '../src/api'
import { AuditView, FinalView, RankingView } from '../src/SelectionPanel'

const study = (over: Partial<SelectionStudy> = {}): SelectionStudy => ({
  id: 's1', created: 1, status: 'ranked', name: null, symbol: 'XAUUSD', strategy: 'diag', timeframe: 'M15',
  axes: [{ param: 'every', values: [5, 7] }], candidates: [{ index: 0, params: { every: 5 } }, { index: 1, params: { every: 7 } }],
  criteria: { weights: { cost: 1 }, cost_multiplier: 1.5, min_test_trades: 30, saved_at: 1 },
  development: { start: 0, end: 10 }, final_period: { start: 100, end: 200, sealed: true, fraction: 0.2 }, contamination: [],
  ranking: [
    { index: 1, rank: 1, params: { every: 7 }, eligible: true, score: 0.8, test_trades: 40, expectancy: 1.5, cost_expectancy: 1.2, worst_drawdown_percent: 3, stability: 1, sensitivity: 0, percentiles: {} },
    { index: 0, rank: 2, params: { every: 5 }, eligible: false, reason: 'trade uji 4 < syarat 30', score: null, test_trades: 4, expectancy: 9, cost_expectancy: 8, worst_drawdown_percent: 1, stability: 0.5, sensitivity: 0, percentiles: null },
  ],
  overfitting: { n_candidates: 2, n_folds: 1, n_backtests: 6, folds: [{ fold: 1, candidate: 1, params: { every: 7 }, train_expectancy: 3, test_expectancy: 1, degradation_percent: 66.7, oos_percentile: 0.5 }],
    mean_degradation_percent: 66.7, walk_forward_efficiency: 0.33, mean_oos_percentile: 0.5, share_below_median: 0 },
  locked: null, final: null, ...over,
})

describe('RankingView', () => {
  it('shows the ranking, the reason for an ineligible candidate and the overfitting block', () => {
    const html = renderToStaticMarkup(<RankingView study={study()} onLock={() => {}} />)
    expect(html.match(/data-testid="rank-row"/g)).toHaveLength(2)
    expect(html).toContain('tidak layak: trade uji 4 &lt; syarat 30')
    expect(html).toContain('data-testid="overfitting"')
    expect(html).toContain('2 kandidat')
  })
  it('offers lock only for eligible candidates of a ranked study', () => {
    expect(renderToStaticMarkup(<RankingView study={study()} onLock={() => {}} />).match(/>Kunci</g)).toHaveLength(1)
    expect(renderToStaticMarkup(<RankingView study={study({ status: 'locked' })} onLock={() => {}} />)).not.toContain('>Kunci<')
  })
  it('says so when there is no ranking yet', () => {
    expect(renderToStaticMarkup(<RankingView study={study({ ranking: null, overfitting: null })} />)).toContain('Belum diranking')
  })
})

describe('FinalView', () => {
  it('does not print null for the hidden error of a failed final', () => {
    const html = renderToStaticMarkup(<FinalView study={study({ status: 'final_evaluated', final: { status: 'failed', candidate: null, params: null, start: 1, end: 2, error: null } as never })} />)
    expect(html).not.toContain('null')
    expect(html).toContain('disembunyikan')
  })
  it('renders a final whose candidate is hidden by a later seal', () => {
    const html = renderToStaticMarkup(<FinalView study={study({ status: 'final_evaluated', final: { status: 'ok', candidate: null, params: null, start: 1, end: 2 } })} />)
    expect(html).toContain('disembunyikan')
    expect(html).not.toContain('Run ')
  })
  it('keeps the final result hidden until it was evaluated', () => {
    const html = renderToStaticMarkup(<FinalView study={study({ final: { status: 'ok', candidate: 1, params: {}, start: 1, end: 2, expectancy: 5 } })} />)
    expect(html).toContain('data-testid="final-sealed"')
    expect(html).not.toContain('data-testid="final"')
  })
  it('shows the result, with the gap to development, once evaluated', () => {
    const html = renderToStaticMarkup(<FinalView study={study({ status: 'final_evaluated', final: { status: 'ok', candidate: 1, params: { every: 7 }, start: 1, end: 2, run_id: 'r9', expectancy: 0.5, development_expectancy: 1.5, gap: -1 } })} />)
    expect(html).toContain('data-testid="final"')
    expect(html).toContain('every=7')
    expect(html).toContain('r9')
  })
  it('reports a failed final run and that the claim is used', () => {
    const html = renderToStaticMarkup(<FinalView study={study({ status: 'final_evaluated', final: { status: 'failed', candidate: 1, params: {}, start: 1, end: 2, error: 'boom' } })} />)
    expect(html).toContain('klaim sudah terpakai')
  })
})

describe('AuditView', () => {
  it('lists the trail in order', () => {
    const html = renderToStaticMarkup(<AuditView rows={[{ seq: 1, ts: 1, action: 'created', detail: {} }, { seq: 2, ts: 2, action: 'criteria_saved', detail: {} }]} />)
    expect(html.match(/data-testid="audit-row"/g)).toHaveLength(2)
  })
})
