import { useEffect, useRef, useState } from 'react'
import { api, type DecisionItem, type DecisionSummary } from './api'
import { formatNumber } from './format'
import { Button, Callout, Dropdown, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui'

export const REASONS: Record<string, string> = {
  warmup_htf: 'Data HTF belum cukup', warmup_active: 'Data candle belum cukup', position_hold: 'Posisi dipertahankan',
  close_requested: 'Tren berubah, minta tutup', trend_neutral: 'Tren HTF netral', short_disabled: 'Short dimatikan',
  no_touch: 'Belum menyentuh MA pullback', no_reclaim: 'Sudah menyentuh, belum menutup balik', signal: 'Sinyal masuk',
}

export const STATUSES: Record<string, string> = {
  filled: 'Terisi', breached_sl: 'Ditolak: SL sudah terlewati', zero_size: 'Ditolak: ukuran nol', insolvent: 'Ditolak: saldo habis',
  insufficient_margin: 'Ditolak: margin kurang', position_open: 'Ditolak: posisi masih ada', censored_end: 'Data habis sebelum dieksekusi',
  resized: 'Ukuran diubah', pending: 'Menunggu',
}

export const rate = (value: number | null) => (value == null ? 'belum ada' : `${+(value * 100).toFixed(1)}%`)

const time = (ms: number | null) => (ms == null ? '–' : new Date(ms).toISOString().slice(0, 16).replace('T', ' '))
const num = (value: number | null) => (value == null ? '–' : formatNumber(value))

function evidence(item: DecisionItem): [string, string][] {
  return [
    ['Candle HTF (UTC)', `${time(item.htf_open_ms)} – ${time(item.htf_end_ms)}`], ['MA cepat HTF', num(item.fast)], ['MA lambat HTF', num(item.slow)],
    ['Close sebelumnya', num(item.prev_close)], ['MA pullback sebelumnya', num(item.ma_prev)], ['Close', num(item.close)], ['MA pullback', num(item.ma_now)],
    ['ATR', num(item.atr)], ['Waktu keputusan (UTC)', time(item.decision_ms)], ['Waktu eksekusi (UTC)', time(item.outcome_ms)], ['Harga fill', num(item.fill_price)],
  ]
}

interface ViewProps {
  summary: DecisionSummary
  items: DecisionItem[]
  code: string
  onCode: (code: string) => void
  more: boolean
  onMore: () => void
  open: number | null
  onOpen: (bar: number | null) => void
  onReplay: (observed: number) => void
}

export function DecisionsView({ summary, items, code, onCode, more, onMore, open, onOpen, onReplay }: ViewProps) {
  const filled = summary.outcomes.filled ?? 0
  const funnel: [string, string, number][] = [['setups', 'Setup', summary.setups], ['signal', 'Sinyal', summary.signal], ['filled', 'Terisi', filled]]
  const rest = [`batal karena tren berubah ${summary.cancelled_trend}`, `masih berjalan ${summary.running}`,
    ...Object.entries(summary.outcomes).filter(([name]) => name !== 'filled').map(([name, n]) => `${(STATUSES[name] ?? name).toLowerCase()} ${n}`)]
  return (
    <section aria-label="Keputusan" data-testid="decisions">
      <h4>Keputusan</h4>
      <p className="note">{summary.bars} candle diperiksa. Satu pullback dihitung satu setup.</p>
      <div className="stats">{funnel.map(([key, label, n]) => <div key={key}><small>{label}</small><b data-testid={`funnel-${key}`}>{n}</b></div>)}</div>
      <p className="note">Setup jadi sinyal {rate(summary.reclaim_rate)} · sinyal terisi {rate(summary.fill_rate)} · {rest.join(' · ')}</p>
      <span>Alasan
        <Dropdown label="Alasan" value={code} options={[{ value: '', label: `Semua (${summary.bars})` }, ...Object.entries(summary.reasons).map(([value, n]) => ({ value, label: `${REASONS[value] ?? value} (${n})` }))]} onChange={onCode} />
      </span>
      <Table aria-label="Daftar keputusan">
        <TableHeader><TableRow><TableHead>Candle (UTC)</TableHead><TableHead>Alasan</TableHead><TableHead>Arah</TableHead><TableHead>Hasil</TableHead></TableRow></TableHeader>
        <TableBody>
          {items.map((item) => (
            <TableRow key={item.bar} className={open === item.bar ? 'active' : ''} data-testid="decision-row">
              <TableCell><Button size="extra-small" variant="tertiary" aria-expanded={open === item.bar} onClick={() => onOpen(open === item.bar ? null : item.bar)}>{time(item.open_ms)}</Button></TableCell>
              <TableCell>
                {REASONS[item.code] ?? item.code}
                {open === item.bar && <div data-testid="decision-evidence">
                  {evidence(item).map(([label, value]) => <div key={label}><small>{label}</small> <b>{value}</b></div>)}
                  {item.trade != null && <p>Trade #{item.trade + 1} pada tabel Hasil</p>}
                  <Button size="extra-small" variant="primary" onClick={() => onReplay(item.observed_ms)}>Putar dari candle ini</Button>
                </div>}
              </TableCell>
              <TableCell>{item.side ?? '–'}</TableCell>
              <TableCell>{item.status ? STATUSES[item.status] ?? item.status : '–'}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {!items.length && <p className="note">Tidak ada candle dengan alasan ini.</p>}
      {more && <Button size="small" variant="secondary" onClick={onMore}>Muat lagi</Button>}
    </section>
  )
}

export function DecisionsPanel({ runId, onReplay }: { runId: string; onReplay: (observed: number) => void }) {
  const [summary, setSummary] = useState<DecisionSummary | null>(null)
  const [items, setItems] = useState<DecisionItem[]>([])
  const [next, setNext] = useState<number | null>(null)
  const [code, setCode] = useState('')
  const [open, setOpen] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)

  const request = useRef(0)

  const fail = (e: unknown) => { setItems([]); setSummary(null); setError((e as Error).message) }

  useEffect(() => {
    const session = ++request.current
    const live = () => session === request.current
    setSummary(null); setItems([]); setNext(null); setOpen(null); setError(null)
    Promise.all([api.decisionSummary(runId), api.decisions(runId, { code: code || undefined })])
      .then(([totals, page]) => { if (live()) { setSummary(totals); setItems(page.items); setNext(page.next_after) } })
      .catch((e) => live() && fail(e))
    return () => { request.current++ }
  }, [runId, code])

  function loadMore() {
    if (next == null) return
    const after = next, session = request.current
    setNext(null)
    api.decisions(runId, { after, code: code || undefined })
      .then((page) => { if (session === request.current) { setItems((old) => [...old, ...page.items]); setNext(page.next_after) } })
      .catch((e) => session === request.current && fail(e))
  }

  function replay(observed: number) {
    const session = request.current
    api.decisionSummary(runId)
      .then(() => { if (session === request.current) onReplay(observed) })
      .catch((e) => session === request.current && fail(e))
  }

  if (error) return <Callout variant="warning" description={error} />
  if (!summary) return <p className="note">Memuat catatan keputusan…</p>
  return <DecisionsView summary={summary} items={items} code={code} onCode={setCode} more={next != null} onMore={loadMore} open={open} onOpen={setOpen} onReplay={replay} />
}
