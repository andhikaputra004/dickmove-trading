import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { OrderRecord } from '../src/api'
import { OrdersPanel, ordersSummary, reasonText } from '../src/OrdersPanel'

const order = (id: number, status: OrderRecord['status'], reason: string | null = null): OrderRecord => ({
  id, side: 'long', kind: 'limit', price: 99, sl: 97, tp: null, placed_at: 0, expires_at: 18e5, status,
  status_time: status === 'open_at_end' ? null : 6e4, fill_price: status === 'filled' ? 99 : null, reason,
})

describe('orders', () => {
  it('summarises only the outcomes that happened', () => {
    expect(ordersSummary([order(0, 'filled'), order(1, 'filled'), order(2, 'expired', 'expired')])).toBe('2 terisi · 1 kedaluwarsa')
    expect(ordersSummary(undefined)).toBe('')
  })
  it('explains reasons in words and falls back to the raw code', () => {
    expect(reasonText('insufficient_margin')).toContain('margin')
    expect(reasonText('mystery')).toBe('mystery')
    expect(reasonText(null)).toBe('–')
  })
  it('renders nothing without pending orders and one row per order otherwise', () => {
    expect(renderToStaticMarkup(<OrdersPanel orders={[]} />)).toBe('')
    const html = renderToStaticMarkup(<OrdersPanel orders={[order(0, 'filled'), order(1, 'rejected', 'insufficient_margin'), order(2, 'open_at_end')]} />)
    expect(html).toContain('Order pending: 1 terisi · 1 ditolak · 1 masih terbuka di akhir data')
    expect(html).toContain('margin tidak cukup saat terisi')
    expect(html.match(/<tr/g)).toHaveLength(4)
  })
})
