import type { OrderRecord } from './api'
import { formatPrice, formatTime } from './format'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui'

const STATUS: Record<OrderRecord['status'], string> = {
  filled: 'Terisi', expired: 'Kedaluwarsa', cancelled: 'Dibatalkan', rejected: 'Ditolak', open_at_end: 'Masih terbuka di akhir data',
}
const REASON: Record<string, string> = {
  expired: 'melewati expiry kalender', cancelled: 'dibatalkan strategi', replaced: 'diganti order pending baru',
  insufficient_margin: 'margin tidak cukup saat terisi', zero_size: 'ukuran posisi nol', insolvent: 'saldo habis',
  breached_sl: 'SL sudah terlewati saat terisi', position_open: 'posisi searah sudah terbuka',
}

/** One line such as "3 terisi · 2 kedaluwarsa" (only the outcomes that happened); empty when there were no pending orders. */
export function ordersSummary(orders: OrderRecord[] | undefined): string {
  const count = (status: OrderRecord['status']) => (orders ?? []).filter((o) => o.status === status).length
  return (Object.keys(STATUS) as OrderRecord['status'][]).filter(count).map((s) => `${count(s)} ${STATUS[s].toLowerCase()}`).join(' · ')
}

export const reasonText = (reason: string | null) => (reason ? REASON[reason] ?? reason : '–')

/** Every pending (limit/stop) order with how it ended: filled, expired, cancelled or rejected. */
export function OrdersPanel({ orders }: { orders?: OrderRecord[] }) {
  if (!orders?.length) return null
  return (
    <details>
      <summary data-testid="orders-summary">Order pending: {ordersSummary(orders)}</summary>
      <Table aria-label="Order pending"><TableHeader><TableRow>
        <TableHead>Dibuat</TableHead><TableHead>Jenis</TableHead><TableHead>Harga</TableHead><TableHead>Expiry</TableHead><TableHead>Hasil</TableHead><TableHead>Waktu</TableHead><TableHead>Harga isi</TableHead><TableHead>Alasan</TableHead>
      </TableRow></TableHeader><TableBody>
        {orders.map((o) => (
          <TableRow key={o.id}>
            <TableCell>{formatTime(o.placed_at)}</TableCell><TableCell>{o.side === 'long' ? 'Buy' : 'Sell'} {o.kind}</TableCell><TableCell>{formatPrice(o.price)}</TableCell>
            <TableCell>{formatTime(o.expires_at)}</TableCell><TableCell>{STATUS[o.status]}</TableCell><TableCell>{o.status_time == null ? '–' : formatTime(o.status_time)}</TableCell>
            <TableCell>{o.fill_price == null ? '–' : formatPrice(o.fill_price)}</TableCell><TableCell>{reasonText(o.reason)}</TableCell>
          </TableRow>
        ))}
      </TableBody></Table>
    </details>
  )
}
