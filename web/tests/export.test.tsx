import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { Trade } from '../src/api'
import { ExportLinks } from '../src/ExportLinks'
import { PAGE_SIZE, pageCount, pageOf, TradeTable } from '../src/TradeTable'
import { api } from '../src/api'

const trades = (n: number): Trade[] => Array.from({ length: n }, (_, i) => ({
  side: 'long', lots: 0.1, entry_time: i * 6e4, entry_price: 1, exit_time: i * 6e4 + 1, exit_price: 2, reason: i === 0 ? 'stop_out' : 'tp', pnl: i, sl: null, tp: null, swap: -0.5,
}))

describe('pagination', () => {
  it('splits every trade into pages, newest first, with nothing cut', () => {
    const all = trades(1234)
    expect(pageCount(all.length)).toBe(Math.ceil(1234 / PAGE_SIZE))
    const seen = Array.from({ length: pageCount(all.length) }, (_, p) => pageOf(all, p)).flat()
    expect(seen).toHaveLength(1234)
    expect(seen[0].pnl).toBe(1233)
    expect(seen[1233].pnl).toBe(0)
  })
  it('has one page for an empty list and clamps the page index', () => {
    expect(pageCount(0)).toBe(1)
    expect(pageOf(trades(3), 99)).toHaveLength(3)
    expect(pageOf(trades(3), -5)).toHaveLength(3)
  })
})

describe('TradeTable', () => {
  const render = (n: number) => renderToStaticMarkup(<TradeTable trades={trades(n)} onJump={() => {}} />)
  it('shows one page, the total and the swap column', () => {
    const html = render(1234)
    expect(html.match(/data-testid="trade-row"/g)).toHaveLength(PAGE_SIZE)
    expect(html).toContain('1234')
    expect(html).toContain('Swap')
    expect(html).not.toContain('500 trade terakhir')
  })
  it('has no pager for a single page', () => expect(render(5)).not.toContain('Berikutnya'))
})

describe('ExportLinks', () => {
  it('links the four downloads for the run', () => {
    const html = renderToStaticMarkup(<ExportLinks runId="abc" />)
    for (const path of ['trades.csv', 'equity.csv', 'export.json', 'report.html']) expect(html).toContain(`/api/runs/abc/${path}`)
    expect(html.match(/download/g)!.length).toBeGreaterThanOrEqual(4)
    expect(api.exportUrl('abc', 'report.html')).toBe('/api/runs/abc/report.html')
  })
})
