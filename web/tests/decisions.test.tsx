import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, type DecisionItem, type DecisionSummary } from '../src/api'
import { canLogDecisions } from '../src/BacktestPanel'
import { DecisionsView, rate } from '../src/DecisionsPanel'

const summary: DecisionSummary = {
  bars: 100, reasons: { no_reclaim: 40, signal: 4, position_hold: 56 }, setups: 10, signal: 4, cancelled_trend: 5, running: 1,
  outcomes: { filled: 2, insufficient_margin: 1, censored_end: 1 }, reclaim_rate: 0.4, fill_rate: 2 / 3,
}
const item: DecisionItem = {
  bar: 7, open_ms: Date.UTC(2024, 0, 2, 9, 55), decision_ms: Date.UTC(2024, 0, 2, 10), observed_ms: Date.UTC(2024, 0, 2, 9, 59),
  code: 'signal', side: 'long', htf_open_ms: Date.UTC(2024, 0, 2, 6), htf_end_ms: Date.UTC(2024, 0, 2, 10), fast: 2001, slow: 2000,
  ma_prev: 1999, ma_now: 1999.5, prev_close: 1998, close: 2002, atr: 1.5, fill_price: 2002.3, status: 'filled',
  outcome_ms: Date.UTC(2024, 0, 2, 10), trade: 0, setup: 5,
}
const view = (extra: Partial<Parameters<typeof DecisionsView>[0]> = {}) =>
  renderToStaticMarkup(<DecisionsView summary={summary} items={[item]} code="" onCode={() => {}} more={false} onMore={() => {}} open={null} onOpen={() => {}} onReplay={() => {}} {...extra} />)

afterEach(() => vi.unstubAllGlobals())

describe('DecisionsView', () => {
  it('shows the funnel of unique setups with its rates', () => {
    const html = view()
    expect(html).toContain('data-testid="funnel-setups"')
    expect(html).toMatch(/funnel-setups"[^>]*>10</)
    expect(html).toMatch(/funnel-signal"[^>]*>4</)
    expect(html).toMatch(/funnel-filled"[^>]*>2</)
    expect(html).toContain('40%')
    expect(html).toContain('66.7%')
  })
  it('lists candles with a readable reason and opens the evidence of the chosen one', () => {
    expect(view()).toContain('Sinyal masuk')
    expect(view()).not.toContain('Putar dari candle ini')
    const open = view({ open: 7 })
    expect(open).toContain('Putar dari candle ini')
    expect(open).toContain('MA cepat HTF')
    expect(open).toContain('Trade #1')
  })
  it('offers more rows only when the server has more', () => {
    expect(view()).not.toContain('Muat lagi')
    expect(view({ more: true })).toContain('Muat lagi')
  })
  it('says there is no execution instead of dividing by zero', () => {
    expect(rate(null)).toBe('belum ada')
    expect(rate(0.4)).toBe('40%')
  })
})

describe('decision log request', () => {
  it('is offered only for a plain exploration run of the pullback strategy', () => {
    const plain = { strategy: 'mtf_trend_pullback', mode: 'explore', split: false, study: '' }
    expect(canLogDecisions(plain)).toBe(true)
    for (const change of [{ strategy: 'ma_cross' }, { mode: 'strict' }, { split: true }, { study: 'a' }]) expect(canLogDecisions({ ...plain, ...change })).toBe(false)
  })
  it('asks for the next page with the chosen reason', async () => {
    const fetch = vi.fn(async (_url: string) => new Response(JSON.stringify({ items: [], next_after: null })))
    vi.stubGlobal('fetch', fetch)
    await api.decisions('abc', { after: 99, code: 'signal' })
    await api.decisionSummary('abc')
    expect(fetch.mock.calls.map((c) => c[0])).toEqual(['/api/runs/abc/decisions?after=99&code=signal', '/api/runs/abc/decisions/summary'])
  })
})
