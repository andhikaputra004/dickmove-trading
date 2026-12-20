import { useCallback, useEffect, useState } from 'react'
import { api, type ExperimentChange, type ExperimentRecord, type Finding, type Findings } from './api'
import { formatNumber, formatTime } from './format'
import { JobProgress } from './JobProgress'
import { useJob } from './jobs'
import { Button, Callout, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui'

const n = (value: number | null | undefined) => (value == null ? '–' : formatNumber(value))
export const VERDICT: Record<string, string> = { better: 'Lebih baik', worse: 'Lebih buruk', inconclusive: 'Tidak meyakinkan', insufficient_evidence: 'Bukti kurang' }
export const STATUS: Record<string, string> = { succeeded: 'Selesai', failed: 'Gagal', rejected: 'Ditolak', no_signals: 'Tanpa sinyal' }

export const describeChange = (change: unknown): string => {
  const c = change as ExperimentChange | null
  if (c && typeof c === 'object' && !Array.isArray(c)) {
    if (c.type === 'param') return `parameter ${c.name} = ${c.value}`
    if (c.type === 'exclude') return `kecualikan ${c.dimension}: ${(c.values ?? []).join(', ')}`
  }
  return JSON.stringify(change)
}

export function FindingsView({ report, onTest, busy }: { report: Findings; onTest?: (finding: Finding) => void; busy?: boolean }) {
  if (!report.findings.length) return <Callout variant="info" description={report.note} />
  return (
    <div data-testid="findings">
      <p className="note">{report.note}</p>
      {report.findings.map((f) => (
        <article key={f.id} className="finding" data-testid="finding">
          <h5>{f.title} <b className={`badge ${f.strength === 'weak' ? 'loss' : ''}`}>{f.strength === 'strong' ? 'bukti kuat' : 'bukti lemah'}</b></h5>
          <p>{f.statement}</p>
          <p className="note">Sampel: {f.sample_size} trade ({f.evidence.trade_count} id trade sebagai bukti) · Ketidakpastian ({f.uncertainty.method}): {f.uncertainty.low == null ? (f.uncertainty.note ?? '–') : `${formatNumber(f.uncertainty.low)} … ${formatNumber(f.uncertainty.high)} (${Math.round(f.uncertainty.level * 100)}%)`}</p>
          <p className="note">Hipotesis: {f.hypothesis.text}{f.hypothesis.note ? ` (${f.hypothesis.note})` : ''}</p>
          {f.recommendation ? <p data-testid="recommendation"><b>Rekomendasi:</b> {f.recommendation}</p> : <p className="note" data-testid="withheld">Rekomendasi ditahan: {f.withheld_reason}</p>}
          {f.hypothesis.experiment && onTest && <Button size="extra-small" variant="secondary" disabled={busy} onClick={() => onTest(f)}>Uji hipotesis (eksperimen)</Button>}
        </article>
      ))}
    </div>
  )
}

export function ExperimentsView({ records }: { records: ExperimentRecord[] }) {
  if (!records.length) return <p className="note">Belum ada eksperimen untuk run ini.</p>
  return (
    <Table aria-label="Catatan eksperimen">
      <TableHeader><TableRow><TableHead>Waktu</TableHead><TableHead>Perubahan</TableHead><TableHead>Status</TableHead><TableHead>Hasil</TableHead><TableHead>Δ expectancy</TableHead><TableHead>CI</TableHead><TableHead>Seed</TableHead></TableRow></TableHeader>
      <TableBody>{records.map((r) => (
        <TableRow key={r.id} data-testid="experiment-row">
          <TableCell>{formatTime(r.created)}</TableCell><TableCell>{describeChange(r.change)}</TableCell><TableCell>{STATUS[r.status] ?? r.status}{r.error ? ` – ${r.error.slice(0, 120)}` : ''}</TableCell>
          <TableCell>{r.comparison ? `${VERDICT[r.comparison.verdict]}${r.comparison.reason ? ` (${r.comparison.reason})` : ''}` : '–'}</TableCell>
          <TableCell>{n(r.comparison?.delta.expectancy)}</TableCell>
          <TableCell>{r.comparison?.ci_expectancy_delta ? `${n(r.comparison.ci_expectancy_delta.low)} … ${n(r.comparison.ci_expectancy_delta.high)}` : '–'}</TableCell><TableCell>{r.seed}</TableCell>
        </TableRow>
      ))}</TableBody>
    </Table>
  )
}

/** Findings of a run and the experiments run from them (one change against the baseline, everything logged). */
export function FindingsPanel({ runId }: { runId: string }) {
  const [report, setReport] = useState<Findings | null>(null)
  const [records, setRecords] = useState<ExperimentRecord[]>([])
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const { job, run, cancel } = useJob()
  const reload = useCallback(() => api.experiments().then((all) => setRecords(all.filter((r) => r.baseline_run_id === runId))).catch(() => undefined), [runId])
  useEffect(() => {
    let live = true
    setReport(null); setError(null)
    api.findings(runId).then((r) => live && setReport(r)).catch((e) => live && setError(e instanceof Error ? e.message : String(e)))
    reload()
    return () => { live = false }
  }, [runId, reload])
  const test = (finding: Finding) => {
    setBusy(true); setError(null)
    run('experiment', { run_id: runId, change: finding.hypothesis.experiment, finding_id: finding.id, hypothesis: finding.hypothesis.text })
      .catch((e) => setError(e instanceof Error ? e.message : String(e))).finally(() => { setBusy(false); reload() })
  }
  return (
    <section aria-label="Temuan dan eksperimen">
      <h4>Temuan</h4>
      {error && <Callout variant="warning" description={error} />}
      {report ? <FindingsView report={report} onTest={test} busy={busy} /> : !error && <p className="note">Menyusun temuan…</p>}
      {busy && <JobProgress job={job} label="Eksperimen" onCancel={cancel} />}
      <h4>Catatan eksperimen</h4>
      <ExperimentsView records={records} />
    </section>
  )
}
