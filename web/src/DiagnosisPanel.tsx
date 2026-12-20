import { useEffect, useState } from 'react'
import { api, type Diagnosis, type DiagnosisGroup, type Trade } from './api'
import { formatNumber } from './format'
import { EntryExitPanel } from './EntryExitPanel'
import { FindingsPanel } from './FindingsPanel'
import { ReplaySlPanel } from './ReplaySlPanel'
import { TradeTable } from './TradeTable'
import { Button, Callout, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui'

export const DIMENSIONS: [string, string][] = [
  ['session', 'Sesi'], ['weekday', 'Hari'], ['hour', 'Jam'], ['direction', 'Arah'], ['regime', 'Tren / range'],
  ['volatility', 'Volatilitas'], ['htf_trend', 'Tren HTF'],
]

/** The trades behind one group (the link of a group to its trades), in the order of the run. */
export function tradesOf(trades: Trade[], group: Pick<DiagnosisGroup, 'trade_ids'>): Trade[] {
  const ids = new Set(group.trade_ids)
  return trades.filter((t) => t.id !== undefined && ids.has(t.id))
}

const r = (value: number | null) => (value == null ? '–' : formatNumber(value))

/** Pure view of a diagnosis: one table per dimension, with flags for small samples and overlapping sessions. */
export function DiagnosisView({ report, trades, onJump, runId }: { report: Diagnosis; trades: Trade[]; onJump: (time: number) => void; runId?: string }) {
  const [open, setOpen] = useState<{ dimension: string; key: string | number } | null>(null)
  if (report.empty) return <Callout variant="info" description="Run ini tidak punya transaksi, jadi tidak ada yang bisa dikelompokkan." />
  const group = open ? report.dimensions[open.dimension]?.groups.find((g) => g.key === open.key) : undefined
  return (
    <div data-testid="diagnosis">
      <p className="note">{report.trades} trade · rekonsiliasi {report.reconciliation.ok ? 'cocok (selisih 0)' : 'TIDAK COCOK'} · grup dengan kurang dari {report.min_sample} trade ditandai sampel kecil · HTF {report.htf}
        {runId && <> · <a className="download" href={api.diagnosisCsvUrl(runId)} download>Unduh diagnosis (CSV)</a></>}</p>
      {!report.reconciliation.ok && <Callout variant="danger" description="Jumlah atau PnL kelompok tidak sama dengan total: jangan percaya tabel ini." />}
      {report.warnings.map((w) => <Callout key={w} variant="info" description={w} />)}
      {DIMENSIONS.map(([name, label]) => (
        <details key={name} open={name === 'session'}>
          <summary>{label}</summary>
          <p className="note">{report.definitions[name]}</p>
          <Table aria-label={label}>
            <TableHeader><TableRow><TableHead>Kelompok</TableHead><TableHead>Trade</TableHead><TableHead>R bersih</TableHead><TableHead>PF</TableHead><TableHead>Win %</TableHead><TableHead>PnL</TableHead><TableHead /></TableRow></TableHeader>
            <TableBody>
              {report.dimensions[name].groups.map((g) => (
                <TableRow key={String(g.key)} data-testid="diagnosis-group">
                  <TableCell>{String(g.key)}{g.overlap && <b className="badge" title="Lebih dari satu sesi aktif">tumpang tindih</b>}{g.small_sample && <b className="badge loss" title={`Kurang dari ${report.min_sample} trade`}>sampel kecil</b>}</TableCell>
                  <TableCell>{g.n}</TableCell><TableCell className={(g.avg_r ?? 0) >= 0 ? 'win' : 'loss'}>{r(g.avg_r)}{g.n_without_r ? ` (${g.n_without_r} tanpa SL)` : ''}</TableCell>
                  <TableCell>{r(g.profit_factor)}</TableCell><TableCell>{r(g.win_rate)}</TableCell><TableCell className={g.net_pnl >= 0 ? 'win' : 'loss'}>{formatNumber(g.net_pnl)}</TableCell>
                  <TableCell><Button size="extra-small" variant="tertiary" onClick={() => setOpen({ dimension: name, key: g.key })}>Lihat trade</Button></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </details>
      ))}
      <p className="note">{report.definitions.stats}</p>
      {group && open && (
        <section aria-label="Trade kelompok">
          <h4>{DIMENSIONS.find(([n]) => n === open.dimension)?.[1]}: {String(open.key)} ({group.n} trade) <Button size="extra-small" variant="tertiary" onClick={() => setOpen(null)}>Tutup</Button></h4>
          <TradeTable trades={tradesOf(trades, group)} onJump={onJump} />
        </section>
      )}
    </div>
  )
}

/** The Diagnosis tab of a run: asks the server for the grouping and shows it. */
export function DiagnosisPanel({ runId, trades, onJump }: { runId: string; trades: Trade[]; onJump: (time: number) => void }) {
  const [report, setReport] = useState<Diagnosis | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    setReport(null); setError(null)
    api.diagnosis(runId).then((d) => live && setReport(d)).catch((e) => live && setError(e instanceof Error ? e.message : String(e)))
    return () => { live = false }
  }, [runId])
  if (error) return <Callout variant="warning" description={error} />
  if (!report) return <p className="note">Menghitung diagnosis…</p>
  return <><DiagnosisView report={report} trades={trades} onJump={onJump} runId={runId} /><ReplaySlPanel runId={runId} /><EntryExitPanel runId={runId} /><FindingsPanel runId={runId} /></>
}
