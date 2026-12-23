import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { LabEvent, LabPlan, LabView } from '../src/api'
import { knownEvents, newDraft, opportunities, PlanView, reasonText, Results } from '../src/LabPanel'

const event = (extra: Partial<LabEvent>): LabEvent => ({
  fold: 1, arm: 'bos', setup_id: 'a', seq: 0, type: 'sweep', observed_at: 0, available_at: 0, decision_at: null, htf_end: 0,
  reason: null, order_id: null, trade_id: null, ...extra,
})
const dataset = { id: 'd', symbol: 'XAUUSD' } as Parameters<typeof newDraft>[0]

describe('Lab', () => {
  it('keeps "did not happen", "not known yet" and "not available" apart', () => {
    expect(reasonText('no_bos')).toContain('tidak terjadi')
    expect(reasonText('censored')).toContain('belum diketahui')
    expect(reasonText('gap')).toContain('tidak tersedia')
  })

  it('lists nothing about the order outcome at the decision itself', () => {
    const events = [event({}), event({ seq: 1, type: 'order' }), event({ seq: 2, type: 'fill', price: 5 }), event({ seq: 3, type: 'exit', available_at: 9 })]
    expect(knownEvents(events, 0, true).map((e) => e.type)).toEqual(['sweep', 'order'])
    expect(knownEvents(events, 9, false)).toHaveLength(4)
  })

  it('sizes the contract by market', () => {
    const size = (symbol: string) => newDraft({ ...dataset, symbol }).account.contract_size
    expect([size('XAUUSD'), size('XAGUSD'), size('EURUSD'), size('BTCUSD')]).toEqual([100, 5000, 100000, 1])
  })

  it('gives every opportunity of an arm one state', () => {
    const rows = opportunities([
      event({}), event({ seq: 1, type: 'rejected', reason: 'no_pivot' }),
      event({ setup_id: 'b' }), event({ setup_id: 'b', seq: 1, type: 'exit', reason: 'tp', pnl: 5 }),
      event({ arm: 'control' }),
    ], 'bos')
    expect(rows.map((r) => r.reason)).toEqual(['no_pivot', 'filled'])
    expect(rows[1].state).toContain('keluar (tp)')
  })

  it('announces the seal and the family trial count before freezing', () => {
    const plan: LabPlan = {
      symbol: 'XAUUSD', holdout_start: Date.UTC(2024, 4, 1, 21), holdout_end: Date.UTC(2024, 5, 1), tick: 0.01, changed: [], family_trials: 3,
      seen_before: { runs: ['r1'], final_evaluations: [] }, suggested_contract_size: 100,
    }
    const html = renderToStaticMarkup(<PlanView draft={newDraft(dataset)} plan={plan} />)
    expect(html).toContain('menyegel XAUUSD dari 2024-05-01 21:00')
    expect(html).toMatch(/family-trials">3</)
    expect(html).toContain('tidak lagi blind')
  })

  it('shows a failed attempt as failed, never as a result', () => {
    const view: LabView = { attempt: { id: 'x', attempt_no: 1, status: 'failed', created: 0, error: 'Hash partisi berubah' }, evidence: null }
    const html = renderToStaticMarkup(<Results view={view} />)
    expect(html).toContain('Hash partisi berubah')
    expect(html).not.toContain('verdict')
  })
})
