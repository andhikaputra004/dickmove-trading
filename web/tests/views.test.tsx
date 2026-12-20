import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { CostSensitivity, Run, Validation, XRay } from '../src/api'
import { CompareView, XRayView, compareRows } from '../src/CompareRuns'
import { CostView, ValidationView } from '../src/ValidationPanel'
import { captureBadge, engineBadge } from '../src/BacktestPanel'

const metrics = (extra = {}) => ({ trades: 5, net_profit: 120, win_rate: 60, profit_factor: 1.5, expectancy: 24, max_drawdown: 50, max_drawdown_percent: 2, ...extra })
const run = (id: string, extra: Partial<Run> = {}) => ({
  id, strategy: 'ma', symbol: 'EURUSD', timeframe: 'H1', config: { capital: 10000 }, metrics: metrics({ sharpe: 1.234, sortino: 2, var_95: 0.01, cvar_95: 0.02 }),
  equity: [{ timestamp: 0, equity: 10000, drawdown: 0 }, { timestamp: 86400000, equity: 10100, drawdown: 0 }], engine_version: '3', stop_outs: [], ...extra,
}) as unknown as Run

const validation: Validation = {
  n_trials: 7, n_trials_source: 'study', daily_observations: 120, psr: 0.91, dsr: 0.42,
  monte_carlo: { n_simulations: 1000, n_trades: 30, observed_sharpe: 0.2, p_value_sharpe: 0.04, observed_max_dd_percent: 5, p_value_max_dd: 0.3, sharpe_p5: -0.1, sharpe_p95: 0.3, max_dd_percent_p95: 9,
    equity_paths: { p5: [1, 2, 3], p25: [1, 2, 4], p50: [1, 3, 5], p75: [1, 4, 6], p95: [1, 5, 7] }, equity_path_index: [0, 1, 2] },
  bootstrap: { ci_lower: -0.5, ci_upper: 1.5, median_sharpe: 0.5, prob_positive: 0.8, confidence: 0.95, n_bootstrap: 1000, n_returns: 100 },
}

describe('ValidationView', () => {
  const html = renderToStaticMarkup(<ValidationView validation={validation} />)
  it('shows the fan chart, the Sharpe interval, DSR and the trial count it used', () => {
    expect(html).toContain('data-testid="fan-chart"')
    expect(html).toContain('data-band="p5-p95"')
    expect(html).toMatch(/data-testid="DSR">42\.0%/)
    expect(html).toContain('-0.50 … 1.50')
    expect(html).toContain('n = 7 percobaan (dari study)')
  })
  it('degrades to a warning when a section failed instead of crashing', () => {
    const bad = { ...validation, monte_carlo: { error: 'Jalur ekuitas <= 0' }, bootstrap: { error: 'terlalu pendek' }, dsr: null }
    const out = renderToStaticMarkup(<ValidationView validation={bad as Validation} />)
    expect(out).toContain('Monte Carlo: Jalur ekuitas')
    expect(out).toContain('Bootstrap: terlalu pendek')
    expect(out).not.toContain('fan-chart')
  })
})

describe('CostView', () => {
  const cost: CostSensitivity = { run_id: 'r', costs: { spread: 1 }, break_even_multiplier: 2.5,
    scenarios: [0, 1, 2].map((m) => ({ multiplier: m, swap: true, metrics: metrics({ net_profit: 100 - 40 * m }) as never, stop_outs: 0 })) }
  it('lists every multiplier and the break-even', () => {
    const html = renderToStaticMarkup(<CostView cost={cost} />)
    expect(html).toContain('×2.50')
    expect(html.match(/<tr/g)).toHaveLength(4)
  })
  it('says so when there is no break-even', () => {
    expect(renderToStaticMarkup(<CostView cost={{ ...cost, break_even_multiplier: null }} />)).toContain('tidak tercapai')
  })
})

describe('CompareView', () => {
  it('has a column per run, an equity overlay and a dash for pre-v3 figures', () => {
    const old = run('b', { metrics: metrics() as never, engine_version: undefined, stop_outs: undefined })
    const rows = Object.fromEntries(compareRows([run('a'), old]))
    expect(rows['Sharpe (MTM)']).toEqual(['1.23', '–'])
    expect(rows['Stop-out']).toEqual(['0', '–'])
    const html = renderToStaticMarkup(<CompareView runs={[run('a'), old]} />)
    expect(html).toContain('data-testid="overlay"')
    expect(html.match(/<polyline/g)).toHaveLength(2)
  })
})

describe('XRayView', () => {
  const xray = {
    labels: ['EURUSD', 'XAUUSD'], weights: [0.5, 0.5], alignment: { days: 40, start: 0, end: 86400000, join: 'inner', dropped_days: 2 },
    concentration: { hhi: 0.5, effective_n: 2, risk_contribution: [0.6, 0.4], diversification_ratio: 1.2, top_weight: 0.5 },
    volatility: { portfolio_annual: 0.1, runs_annual: [0.1, 0.2] }, metrics: metrics({ sharpe: 1, var_95: 0.01, cvar_95: 0.02 }), drawdown_episodes: [],
    correlation: { labels: ['EURUSD', 'XAUUSD'], matrix: [[1, 0.4], [0.4, null]] }, equity: [],
    regime: { detector: 'FUSED', window: 20, enter: 0.65, exit: 0.45, segments: [], crowded_share: 0.25, crowded_now: true,
      timeline: [{ time: 0, score: 0.7, edge_density: 1, mean_correlation: 0.7, crowded: true }, { time: 1, score: 0.8, edge_density: 1, mean_correlation: 0.8, crowded: true }] },
  } as unknown as XRay
  it('shows concentration, the correlation matrix (null as a dash) and the regime state', () => {
    const html = renderToStaticMarkup(<XRayView xray={xray} />)
    expect(html).toContain('data-testid="effective-n">2.00')
    expect(html).toContain('data-testid="corr-0-1"')
    expect(html).toContain('>–</td>')
    expect(html).toContain('semua pair bergerak searah')
    expect(html).toContain('data-testid="regime"')
  })
})

describe('engineBadge', () => {
  it('names the engine version, and marks runs from before it existed', () => {
    expect(engineBadge(run('a'))).toBe('ENGINE v3')
    expect(engineBadge(run('a', { engine_version: undefined }))).toBe('ENGINE lama')
  })
})

describe('captureBadge', () => {
  it('flags an old run whose capture data is missing, and only that', () => {
    const capture = (legacy: boolean) => ({ version: 1, legacy, trades: 3, flagged: {}, note: '' })
    expect(captureBadge(run('a', { capture: capture(true) }))).toContain('tidak lengkap')
    expect(captureBadge(run('a', { capture: capture(false) }))).toBeNull()
    expect(captureBadge(run('a'))).toBeNull()
  })
})
