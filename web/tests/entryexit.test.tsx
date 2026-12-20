import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { CostBridge, EntryExit, EntryVariants } from '../src/api'
import { CostBridgeView, EntryExitPanel, EntryExitView, METRIC_LABEL, VariantsView } from '../src/EntryExitPanel'

const bridge: CostBridge = { trades: 3, gross: 100, spread: 10, slippage: 4, commission: 6, swap_cost: 5, costs_total: 25, net: 75, cost_share_pct: 25, reconciliation: 0, definition: 'bruto → neto' }
const metric = (mean: number) => ({ n: 3, mean, median: mean, denominator: 'penyebut x' })
const report = (extra: Partial<EntryExit> = {}): EntryExit => ({
  version: 1, run_id: 'r', definitions: {}, timing: [{ trade_id: 1, source: 'pending', delay_minutes: 4, signal_close: 1, entry_vs_signal_r: 0 }, { trade_id: 2, source: 'market', delay_minutes: 0, signal_close: 1, entry_vs_signal_r: 0.1 }],
  efficiency: { trades: 3, n_ambiguous: 1, small_sample: true, metrics: { exit_efficiency: metric(0.5), sl_usage: metric(0.4), tp_reach: metric(0.7), unrealized_r: metric(1.2) }, by_outcome: { win: {}, loss: {} } },
  cost_bridge: bridge, ...extra,
})

describe('CostBridgeView', () => {
  it('lists gross, every cost and net, and says the reconciliation matched', () => {
    const html = renderToStaticMarkup(<CostBridgeView bridge={bridge} />)
    for (const label of ['Bruto', 'Spread', 'Slippage', 'Komisi', 'Swap', 'Neto']) expect(html).toContain(label)
    expect(html).toContain('cocok (selisih 0)')
  })
  it('shouts when it does not reconcile', () => expect(renderToStaticMarkup(<CostBridgeView bridge={{ ...bridge, reconciliation: 0.5 }} />)).toContain('TIDAK COCOK'))
})

describe('EntryExitView', () => {
  it('shows each efficiency metric with its denominator and the small-sample and ambiguity notes', () => {
    const html = renderToStaticMarkup(<EntryExitView report={report()} />)
    expect(html.match(/data-testid="efficiency-row"/g)).toHaveLength(4)
    for (const label of Object.values(METRIC_LABEL)) expect(html).toContain(label)
    expect(html).toContain('penyebut x')
    expect(html).toContain('sampel kecil')
    expect(html).toContain('1 trade ditandai urutan intrabar tidak jelas')
    expect(html).toContain('1 lewat order pending')
  })
  it('adds the stress line only when stress was run', () => {
    expect(renderToStaticMarkup(<EntryExitView report={report()} />)).not.toContain('stress-line')
    const html = renderToStaticMarkup(<EntryExitView report={report({ stress: { engine_gross: 98, bridge_gross: 100, difference: -2, note: 'efek jalur', break_even_multiplier: 3 } })} />)
    expect(html).toContain('stress-line')
    expect(html).toContain('efek jalur')
  })
})

describe('VariantsView', () => {
  const summary = { trades: 2, filled: 1, not_filled: 1, skipped: 0, unresolved: 0, matches_original: 0, variant_total: 3, original_total: 7, delta_pnl: -4, filled_delta: -1, missed_winners: 1, missed_winners_pnl: 5, avoided_losers: 0, avoided_losers_pnl: 0, small_sample: true }
  const variants: EntryVariants = { version: 1, run_id: 'r', trades_considered: 2, trades_total: 3, limited: true, unsupported: [{ trade_id: 3, reason: 'exit_trail' }], definition: 'definisi', variants: [{ name: 'limit_0.5R', kind: 'limit', summary, cases: [] }] }
  it('shows filled, not filled, missed winners and the limits of the simulation', () => {
    const html = renderToStaticMarkup(<VariantsView report={variants} />)
    expect(html).toContain('limit_0.5R')
    expect(html).toContain('Pemenang terlewat')
    expect(html).toContain('1 (5')
    expect(html).toContain('2 dari 3 trade dipertimbangkan (dibatasi)')
    expect(html).toContain('exit_trail')
  })
})

describe('EntryExitPanel', () => {
  it('offers the heavy actions as buttons instead of running them', () => {
    const html = renderToStaticMarkup(<EntryExitPanel runId="abc" />)
    expect(html).toContain('Simulasikan variasi entry')
    expect(html).toContain('Jalankan stress biaya')
    expect(html).not.toContain('data-testid="variants"')
  })
})
