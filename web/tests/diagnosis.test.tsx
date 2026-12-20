import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { Diagnosis, DiagnosisGroup, Trade } from '../src/api'
import { api } from '../src/api'
import { DIMENSIONS, DiagnosisView, tradesOf } from '../src/DiagnosisPanel'

const group = (key: string | number, n: number, ids: number[], extra: Partial<DiagnosisGroup> = {}): DiagnosisGroup => ({
  key, n, wins: 1, win_rate: 50, avg_r: -0.4, n_r: n, n_without_r: 0, profit_factor: 0.8, net_pnl: -12, small_sample: false, trade_ids: ids, ...extra,
})
const dims = Object.fromEntries(DIMENSIONS.map(([name]) => [name, { exclusive: true, groups: [group('a', 2, [1, 2]), group('b', 1, [3], { small_sample: true })], reconciliation: { n_diff: 0, pnl_diff: 0 } }]))
dims.session = { exclusive: true, groups: [group('london+newyork', 2, [1, 2], { overlap: true }), group('asia', 1, [3], { small_sample: true })], reconciliation: { n_diff: 0, pnl_diff: 0 } }
const report = (extra: Partial<Diagnosis> = {}): Diagnosis => ({
  version: 1, run_id: 'r', trades: 3, empty: false, min_sample: 10, htf: 'D1', warnings: [],
  definitions: { ...Object.fromEntries(DIMENSIONS.map(([n]) => [n, `definisi ${n}`])), stats: 'avg_r = pnl / risk_money' },
  dimensions: dims, reconciliation: { ok: true, total_n: 3, total_pnl: -36 }, ...extra,
})
const trades = [1, 2, 3, 4].map((id) => ({ id, side: 'long', lots: 1, entry_time: id * 6e4, entry_price: 1, exit_time: id * 6e4 + 1, exit_price: 2, reason: 'tp', pnl: id, sl: null, tp: null }) as Trade)

describe('DiagnosisView', () => {
  const html = renderToStaticMarkup(<DiagnosisView report={report()} trades={trades} onJump={() => {}} runId="abc" />)
  it('shows every dimension with its definition and the groups', () => {
    for (const [, label] of DIMENSIONS) expect(html).toContain(label)
    expect(html).toContain('definisi session')
    expect(html.match(/data-testid="diagnosis-group"/g)).toHaveLength(DIMENSIONS.length * 2)
    expect(html).toContain('cocok (selisih 0)')
  })
  it('flags small samples and overlapping sessions', () => {
    expect(html).toContain('sampel kecil')
    expect(html).toContain('tumpang tindih')
  })
  it('links the CSV of the run', () => {
    expect(html).toContain('/api/runs/abc/diagnosis.csv')
    expect(api.diagnosisCsvUrl('abc')).toBe('/api/runs/abc/diagnosis.csv')
  })
  it('warns loudly when the reconciliation fails', () => {
    const bad = renderToStaticMarkup(<DiagnosisView report={report({ reconciliation: { ok: false, total_n: 3, total_pnl: 0 } })} trades={trades} onJump={() => {}} />)
    expect(bad).toContain('TIDAK COCOK')
  })
  it('explains an empty run instead of showing empty tables', () => {
    const empty = renderToStaticMarkup(<DiagnosisView report={report({ empty: true, trades: 0 })} trades={[]} onJump={() => {}} />)
    expect(empty).toContain('tidak punya transaksi')
    expect(empty).not.toContain('diagnosis-group')
  })
})

describe('tradesOf', () => {
  it('opens exactly the trades of a group', () => {
    expect(tradesOf(trades, { trade_ids: [2, 4] }).map((t) => t.id)).toEqual([2, 4])
    expect(tradesOf(trades, { trade_ids: [] })).toEqual([])
    expect(tradesOf(trades, { trade_ids: [99] })).toEqual([])
  })
})
