import { useState } from 'react'
import { api, type ReplaySl, type ReplayStatus } from './api'
import { formatNumber } from './format'
import { Button, Callout, Input, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui'

export const DEFAULT_N = 20
export const STATUS_TEXT: Record<ReplayStatus, string> = {
  hit: 'Target tercapai', miss: 'Target tidak tercapai', truncated: 'Terpotong akhir data (tidak bisa dinilai)',
  no_target: 'Tanpa target', ambiguous_order: 'Urutan tidak jelas (bar SL sudah menyentuh target)', no_risk: 'Tanpa risiko awal',
}
const r = (value: number | null) => (value == null ? '–' : formatNumber(value))

/** Pure view of a replay-after-stop report: counts per category, then one row per stopped trade. */
export function ReplaySlView({ report, runId }: { report: ReplaySl; runId?: string }) {
  const s = report.summary
  if (!s.cases) return <Callout variant="info" description="Tidak ada trade yang berakhir di SL pada run ini." />
  return (
    <div data-testid="replay-sl">
      <p className="note" data-testid="replay-summary">
        {s.cases} trade kena SL · {s.evaluable} bisa dinilai · target tercapai dalam {report.n} candle: {s.hit_rate == null ? '–' : `${formatNumber(s.hit_rate)}%`}
        {s.median_minutes_to_target != null && <> · median {formatNumber(s.median_minutes_to_target)} menit (P25 {r(s.p25_minutes_to_target)}, P75 {r(s.p75_minutes_to_target)})</>}
        {s.small_sample && <b className="badge loss">sampel kecil</b>}
        {runId && <> · <a className="download" href={api.replaySlCsvUrl(runId, report.n)} download>Unduh replay (CSV)</a></>}
      </p>
      <Table aria-label="Kategori replay">
        <TableHeader><TableRow><TableHead>Kategori</TableHead><TableHead>Kasus</TableHead></TableRow></TableHeader>
        <TableBody>{(Object.keys(STATUS_TEXT) as ReplayStatus[]).map((k) => <TableRow key={k}><TableCell>{STATUS_TEXT[k]}</TableCell><TableCell data-testid={`replay-${k}`}>{s.by_status[k]}</TableCell></TableRow>)}</TableBody>
      </Table>
      <details>
        <summary>Per trade</summary>
        <Table aria-label="Replay per trade">
          <TableHeader><TableRow><TableHead>Trade</TableHead><TableHead>Hasil</TableHead><TableHead>Menit ke target</TableHead><TableHead>Maks searah (R)</TableHead><TableHead>Maks melawan (R)</TableHead><TableHead>Akhir (R)</TableHead></TableRow></TableHeader>
          <TableBody>
            {report.cases.map((c) => (
              <TableRow key={c.trade_id}>
                <TableCell>{c.trade_id}</TableCell><TableCell>{STATUS_TEXT[c.status]}{c.truncated && c.status === 'hit' ? ' (jendela terpotong)' : ''}</TableCell>
                <TableCell>{c.minutes_to_target ?? '–'}</TableCell><TableCell>{r(c.max_favorable_r)}</TableCell><TableCell>{r(c.max_adverse_r)}</TableCell><TableCell>{r(c.final_move_r)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </details>
    </div>
  )
}

/** Replay after the stop-loss: asks the server (read-only, the run is not changed) for N candles after every stopped trade. */
export function ReplaySlPanel({ runId }: { runId: string }) {
  const [n, setN] = useState(String(DEFAULT_N))
  const [report, setReport] = useState<ReplaySl | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const count = Number(n)
  const valid = Number.isInteger(count) && count >= 1 && count <= 1000
  const run = () => {
    setBusy(true); setError(null)
    api.replaySl(runId, { n: count }).then(setReport).catch((e) => setError(e instanceof Error ? e.message : String(e))).finally(() => setBusy(false))
  }
  return (
    <section aria-label="Replay setelah SL">
      <h4>Replay setelah SL</h4>
      <p className="note">Apakah harga menyentuh target awal dalam N candle setelah SL kena? Hanya membaca data; PnL dan sinyal run tidak berubah.</p>
      <p><Input aria-label="Jumlah candle (N)" type="number" min={1} max={1000} value={n} onChange={(e) => setN(e.target.value)} />{' '}
        <Button size="small" variant="secondary" disabled={!valid || busy} onClick={run}>{busy ? 'Menghitung…' : 'Replay'}</Button></p>
      {error && <Callout variant="warning" description={error} />}
      {report && <ReplaySlView report={report} runId={runId} />}
    </section>
  )
}
