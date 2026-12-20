import { useEffect, useState } from 'react'
import { api, type CostBridge, type EntryExit, type EntryVariants } from './api'
import { formatNumber } from './format'
import { JobProgress } from './JobProgress'
import { useJob } from './jobs'
import { Button, Callout, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui'

const n = (value: number | null | undefined) => (value == null ? '–' : formatNumber(value))
export const METRIC_LABEL: Record<string, string> = {
  exit_efficiency: 'Efisiensi exit', sl_usage: 'Pemakaian SL', tp_reach: 'Jangkauan TP', unrealized_r: 'Profit tak terealisasi (R)',
}

/** Gross to net: every cost the engine booked, with the reconciliation (must be 0). */
export function CostBridgeView({ bridge }: { bridge: CostBridge }) {
  const rows: [string, number][] = [['Bruto', bridge.gross], ['− Spread', -bridge.spread], ['− Slippage', -bridge.slippage], ['− Komisi', -bridge.commission], ['− Swap (biaya)', -bridge.swap_cost], ['= Neto', bridge.net]]
  return (
    <div data-testid="cost-bridge">
      <Table aria-label="Bruto ke neto"><TableBody>
        {rows.map(([label, value]) => <TableRow key={label}><TableCell>{label}</TableCell><TableCell className={value >= 0 ? 'win' : 'loss'}>{formatNumber(value)}</TableCell></TableRow>)}
      </TableBody></Table>
      <p className="note">Biaya memakan {bridge.cost_share_pct == null ? '–' : `${formatNumber(bridge.cost_share_pct)}%`} dari bruto · rekonsiliasi {bridge.reconciliation === 0 ? 'cocok (selisih 0)' : `TIDAK COCOK (${bridge.reconciliation})`}. {bridge.definition}</p>
    </div>
  )
}

export function EntryExitView({ report }: { report: EntryExit }) {
  const e = report.efficiency
  const delays = report.timing.filter((t) => t.source === 'pending')
  return (
    <div data-testid="entry-exit">
      <h5>Efisiensi SL/TP{e.small_sample ? ' (sampel kecil)' : ''}</h5>
      <Table aria-label="Efisiensi">
        <TableHeader><TableRow><TableHead>Metrik</TableHead><TableHead>n</TableHead><TableHead>Rata-rata</TableHead><TableHead>Median</TableHead><TableHead>Penyebut</TableHead></TableRow></TableHeader>
        <TableBody>{Object.entries(e.metrics).map(([k, m]) => (
          <TableRow key={k} data-testid="efficiency-row"><TableCell>{METRIC_LABEL[k] ?? k}</TableCell><TableCell>{m.n}</TableCell><TableCell>{n(m.mean)}</TableCell><TableCell>{n(m.median)}</TableCell><TableCell className="moves">{m.denominator}</TableCell></TableRow>
        ))}</TableBody>
      </Table>
      {e.n_ambiguous > 0 && <p className="note">{e.n_ambiguous} trade ditandai urutan intrabar tidak jelas; MFE/MAE-nya batas bawah.</p>}
      <p className="note">Entry vs sinyal: {report.timing.length} trade, {delays.length} lewat order pending (rata-rata tunda {delays.length ? formatNumber(delays.reduce((s, t) => s + t.delay_minutes, 0) / delays.length) : '–'} menit).</p>
      <h5>Biaya</h5>
      <CostBridgeView bridge={report.cost_bridge} />
      {report.stress && <p className="note" data-testid="stress-line">Stress biaya (mesin, biaya 0×): bruto mesin {n(report.stress.engine_gross)} vs bruto jembatan {formatNumber(report.stress.bridge_gross)}, selisih {n(report.stress.difference)}. {report.stress.note}</p>}
    </div>
  )
}

export function VariantsView({ report }: { report: EntryVariants }) {
  return (
    <div data-testid="variants">
      <p className="note">{report.trades_considered} dari {report.trades_total} trade dipertimbangkan{report.limited ? ' (dibatasi)' : ''}; {report.unsupported.length} tidak didukung ({[...new Set(report.unsupported.map((u) => u.reason))].join(', ') || '–'}). {report.definition}</p>
      <Table aria-label="Variasi entry">
        <TableHeader><TableRow><TableHead>Varian</TableHead><TableHead>Terisi</TableHead><TableHead>Tidak terisi</TableHead><TableHead>PnL varian</TableHead><TableHead>PnL asli</TableHead><TableHead>Selisih</TableHead><TableHead>Pemenang terlewat</TableHead><TableHead>Pecundang terhindar</TableHead></TableRow></TableHeader>
        <TableBody>{report.variants.map((v) => (
          <TableRow key={v.name} data-testid="variant-row"><TableCell>{v.name}{v.summary.small_sample && <b className="badge loss">sampel kecil</b>}</TableCell><TableCell>{v.summary.filled}</TableCell><TableCell>{v.summary.not_filled}</TableCell>
            <TableCell>{formatNumber(v.summary.variant_total)}</TableCell><TableCell>{formatNumber(v.summary.original_total)}</TableCell>
            <TableCell className={v.summary.delta_pnl >= 0 ? 'win' : 'loss'}>{formatNumber(v.summary.delta_pnl)}</TableCell>
            <TableCell>{v.summary.missed_winners} ({formatNumber(v.summary.missed_winners_pnl)})</TableCell><TableCell>{v.summary.avoided_losers} ({formatNumber(v.summary.avoided_losers_pnl)})</TableCell></TableRow>
        ))}</TableBody>
      </Table>
    </div>
  )
}

/** Entry & exit analysis of a run: fast figures at once, entry variants as a background job. */
export function EntryExitPanel({ runId }: { runId: string }) {
  const [report, setReport] = useState<EntryExit | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [variants, setVariants] = useState<EntryVariants | null>(null)
  const [stress, setStress] = useState(false)
  const { job, run, cancel } = useJob()
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    let live = true
    setReport(null); setError(null); setVariants(null)
    api.entryExit(runId, stress).then((r) => live && setReport(r)).catch((e) => live && setError(e instanceof Error ? e.message : String(e)))
    return () => { live = false }
  }, [runId, stress])
  const start = () => {
    setBusy(true); setError(null)
    run<EntryVariants>('entry-variants', { run_id: runId }).then((v) => v && setVariants(v)).catch((e) => setError(e instanceof Error ? e.message : String(e))).finally(() => setBusy(false))
  }
  return (
    <section aria-label="Entry dan exit">
      <h4>Entry &amp; exit</h4>
      {error && <Callout variant="warning" description={error} />}
      {report ? <EntryExitView report={report} /> : !error && <p className="note">Menghitung…</p>}
      <p><Button size="small" variant="secondary" disabled={stress} onClick={() => setStress(true)}>Jalankan stress biaya (mesin)</Button>{' '}
        <Button size="small" variant="secondary" disabled={busy} onClick={start}>Simulasikan variasi entry</Button></p>
      {busy && <JobProgress job={job} label="Variasi entry" onCancel={cancel} />}
      {variants && <VariantsView report={variants} />}
    </section>
  )
}
