import { useState } from 'react'
import type { Trade } from './api'
import { formatNumber, formatTime } from './format'
import { Button, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui'

export const PAGE_SIZE = 100

export const pageCount = (total: number) => Math.max(1, Math.ceil(total / PAGE_SIZE))

/** One page of trades, newest first; the index is clamped so a stale page never shows nothing. */
export function pageOf(trades: Trade[], page: number): Trade[] {
  const at = Math.min(Math.max(0, page), pageCount(trades.length) - 1)
  const to = trades.length - at * PAGE_SIZE
  return trades.slice(Math.max(0, to - PAGE_SIZE), to).reverse()
}

/** Every trade, paged instead of cut off. */
export function TradeTable({ trades, onJump }: { trades: Trade[]; onJump: (time: number) => void }) {
  const [page, setPage] = useState(0)
  const pages = pageCount(trades.length)
  const at = Math.min(page, pages - 1)
  return (
    <>
      <Table>
        <TableHeader><TableRow><TableHead>Sisi</TableHead><TableHead>Lot</TableHead><TableHead>Entry (UTC)</TableHead><TableHead>Harga</TableHead><TableHead>Exit</TableHead><TableHead>Harga</TableHead><TableHead>Alasan</TableHead><TableHead>Swap</TableHead><TableHead>PnL</TableHead></TableRow></TableHeader>
        <TableBody>
          {pageOf(trades, at).map((t) => (
            <TableRow key={`${t.entry_time}-${t.exit_time}-${t.pnl}`} data-testid="trade-row" onClick={() => onJump(t.entry_time)} title="Lihat di chart">
              <TableCell>{t.side}</TableCell><TableCell>{t.lots}</TableCell><TableCell>{formatTime(t.entry_time)}</TableCell><TableCell>{t.entry_price.toFixed(5)}</TableCell>
              <TableCell>{formatTime(t.exit_time)}</TableCell><TableCell>{t.exit_price.toFixed(5)}</TableCell><TableCell>{t.reason}</TableCell>
              <TableCell>{t.swap ? formatNumber(t.swap) : '–'}</TableCell>
              <TableCell className={t.pnl > 0 ? 'win' : 'loss'}>{formatNumber(t.pnl)}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      <p className="note" data-testid="trade-pager">{trades.length} trade · halaman {at + 1} dari {pages}
        {pages > 1 && <>
          {' '}<Button size="extra-small" variant="secondary" disabled={at === 0} onClick={() => setPage(at - 1)}>Sebelumnya</Button>
          {' '}<Button size="extra-small" variant="secondary" disabled={at >= pages - 1} onClick={() => setPage(at + 1)}>Berikutnya</Button>
        </>}
      </p>
    </>
  )
}
