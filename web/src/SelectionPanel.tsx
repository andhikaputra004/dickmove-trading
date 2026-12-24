import { useCallback, useEffect, useState } from 'react'
import { api, type Dataset, type Day, type SelectionAuditRow, type SelectionStudy } from './api'
import { formatNumber, formatTime } from './format'
import { JobProgress } from './JobProgress'
import { useJob } from './jobs'
import { Button, Callout, Input, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui'

const n = (value: number | null | undefined, digits = 2) => (value == null ? '–' : formatNumber(value, digits))
export const STATUS: Record<string, string> = { created: 'Dibuat', running: 'Berjalan', ranked: 'Diranking', locked: 'Dikunci', final_evaluated: 'Final dievaluasi' }
const label = (params: Record<string, unknown>) => Object.entries(params).map(([k, v]) => `${k}=${v}`).join(', ')

/** Ranking and overfitting of the development period. The final result is NOT in here: see FinalView. */
export function RankingView({ study, onLock }: { study: SelectionStudy; onLock?: (candidate: number) => void }) {
  if (!study.ranking || !study.overfitting) return <p className="note">Belum diranking: jalankan study (walk-forward pada periode pengembangan).</p>
  const o = study.overfitting
  return (
    <div data-testid="ranking">
      <Table aria-label="Ranking kandidat">
        <TableHeader><TableRow><TableHead>#</TableHead><TableHead>Kandidat</TableHead><TableHead>Skor</TableHead><TableHead>Trade uji</TableHead><TableHead>Expectancy uji</TableHead><TableHead>Expectancy biaya ×{study.criteria.cost_multiplier}</TableHead><TableHead>DD terburuk %</TableHead><TableHead>Stabilitas</TableHead><TableHead /></TableRow></TableHeader>
        <TableBody>{study.ranking.map((r) => (
          <TableRow key={r.index} data-testid="rank-row">
            <TableCell>{r.rank}</TableCell><TableCell>{label(r.params)}</TableCell><TableCell>{r.eligible ? n(r.score, 3) : `tidak layak: ${r.reason}`}</TableCell>
            <TableCell>{r.test_trades}</TableCell><TableCell>{n(r.expectancy)}</TableCell><TableCell>{n(r.cost_expectancy)}</TableCell><TableCell>{n(r.worst_drawdown_percent)}</TableCell><TableCell>{n(r.stability * 100, 0)}%</TableCell>
            <TableCell>{onLock && study.status === 'ranked' && r.eligible && <Button size="extra-small" variant="secondary" onClick={() => onLock(r.index)}>Kunci</Button>}</TableCell>
          </TableRow>
        ))}</TableBody>
      </Table>
      <h5>Risiko overfitting</h5>
      <p data-testid="overfitting">{o.n_candidates} kandidat · {o.n_backtests} backtest · rata-rata penurunan train→uji {n(o.mean_degradation_percent, 1)}% · walk-forward efficiency {n(o.walk_forward_efficiency)} · peringkat OOS rata-rata {n(o.mean_oos_percentile)} · fold di bawah median {o.share_below_median == null ? '–' : `${Math.round(o.share_below_median * 100)}%`}</p>
      <Table aria-label="Pilihan per fold">
        <TableHeader><TableRow><TableHead>Fold</TableHead><TableHead>Pilihan (berdasar train)</TableHead><TableHead>Train</TableHead><TableHead>Uji</TableHead><TableHead>Penurunan %</TableHead><TableHead>Peringkat OOS</TableHead></TableRow></TableHeader>
        <TableBody>{o.folds.map((f) => (
          <TableRow key={f.fold}><TableCell>{f.fold}</TableCell><TableCell>{f.params ? label(f.params) : 'tidak ada (trade train kurang)'}</TableCell><TableCell>{n(f.train_expectancy)}</TableCell><TableCell>{n(f.test_expectancy)}</TableCell><TableCell>{n(f.degradation_percent, 1)}</TableCell><TableCell>{n(f.oos_percentile)}</TableCell></TableRow>
        ))}</TableBody>
      </Table>
      <p className="note">Ranking memakai jendela uji yang masih di periode pengembangan, jadi tetap bisa overfit. Satu-satunya ukuran jujur adalah evaluasi final.</p>
    </div>
  )
}

/** Shown only after the one final evaluation; before it, only the sealed period is announced. */
export function FinalView({ study }: { study: SelectionStudy }) {
  const f = study.final
  if (study.status !== 'final_evaluated' || !f) {
    return <p className="note" data-testid="final-sealed">Periode final {formatTime(study.final_period.start)} – {formatTime(study.final_period.end)} disegel sampai evaluasi final (satu kali).</p>
  }
  return (
    <section data-testid="final" aria-label="Hasil final">
      <h5>Hasil final (satu kali)</h5>
      {f.status === 'ok'
        ? <p>Kandidat {f.params ? label(f.params) : 'disembunyikan (periode pengembangan disegel)'}: expectancy final {n(f.expectancy)} vs {n(f.development_expectancy)} di pengembangan (selisih {n(f.gap)}).{f.run_id ? ` Run ${f.run_id}.` : ''}</p>
        : <Callout variant="warning" description={`Evaluasi final gagal dan klaim sudah terpakai: ${f.error ?? 'rincian disembunyikan'}`} />}
    </section>
  )
}

export function AuditView({ rows }: { rows: SelectionAuditRow[] }) {
  return (
    <Table aria-label="Jejak audit">
      <TableHeader><TableRow><TableHead>#</TableHead><TableHead>Waktu</TableHead><TableHead>Aksi</TableHead><TableHead>Rincian</TableHead></TableRow></TableHeader>
      <TableBody>{rows.map((r) => <TableRow key={r.seq} data-testid="audit-row"><TableCell>{r.seq}</TableCell><TableCell>{formatTime(r.ts * 1000)}</TableCell><TableCell>{r.action}</TableCell><TableCell>{JSON.stringify(r.detail).slice(0, 160)}</TableCell></TableRow>)}</TableBody>
    </Table>
  )
}

interface Props { dataset: Dataset; timeframe: string; day: Day; strategy: string; params: Record<string, unknown>; config: Record<string, unknown>; projectId?: string }

/** Create a selection study (criteria first), run it, lock one candidate and evaluate it once on the sealed final period. */
export function SelectionPanel({ dataset, timeframe, day, strategy, params, config, projectId }: Props) {
  const [studies, setStudies] = useState<SelectionStudy[]>([])
  const [audit, setAudit] = useState<SelectionAuditRow[]>([])
  const [param, setParam] = useState('')
  const [values, setValues] = useState('')
  const [folds, setFolds] = useState(3)
  const [fraction, setFraction] = useState(20)
  const [minTrades, setMinTrades] = useState(30)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const { job, run, cancel } = useJob()
  const reload = useCallback(() => api.studies().then(setStudies).catch(() => undefined), [])
  useEffect(() => { void reload() }, [reload])
  const current = studies.find((s) => s.symbol === dataset.symbol && s.strategy === strategy) ?? studies.find((s) => s.symbol === dataset.symbol) ?? null

  const guard = async (action: () => Promise<unknown>) => {
    setBusy(true); setError('')
    try { await action() } catch (e) { setError(e instanceof Error ? e.message : String(e)) }
    setBusy(false); void reload()
  }
  const create = () => guard(() => api.createStudy({
    dataset_id: dataset.id, strategy, timeframe, params, config, ...day, axes: [{ param, values: values.split(',').map(Number).filter(Number.isFinite) }],
    n_folds: folds, final_fraction: fraction / 100, criteria: { min_test_trades: minTrades },
    ...(projectId ? { project_id: projectId } : {}),
  }))
  const execute = (study: SelectionStudy) => guard(() => run('selection', { study_id: study.id }))
  const showAudit = (study: SelectionStudy) => guard(async () => setAudit(await api.studyAudit(study.id)))

  return (
    <details className="study-select"><summary>Seleksi kandidat (walk-forward + kunci)</summary>
      <p className="note">Kriteria ditetapkan sekarang dan tidak bisa diubah. Periode final (ujung data) disegel: tidak ada backtest, chart, replay, atau diagnosis yang boleh menyentuhnya sampai evaluasi final satu kali.</p>
      {!current || current.status === 'final_evaluated' ? (
        <>
          <label>Parameter<Input size="small" aria-label="Parameter grid" value={param} onChange={(e) => setParam(e.target.value)} /></label>
          <label>Nilai (pisah koma)<Input size="small" aria-label="Nilai grid" value={values} onChange={(e) => setValues(e.target.value)} /></label>
          <label>Fold<Input size="small" type="number" min="1" max="6" value={folds} onChange={(e) => setFolds(Number(e.target.value))} /></label>
          <label>Porsi final %<Input size="small" type="number" min="5" max="50" value={fraction} onChange={(e) => setFraction(Number(e.target.value))} /></label>
          <label>Min. trade uji<Input size="small" type="number" min="1" value={minTrades} onChange={(e) => setMinTrades(Number(e.target.value))} /></label>
          <Button size="small" variant="secondary" disabled={busy || !strategy || !param || !values.trim()} onClick={create}>Buat study &amp; segel periode final</Button>
        </>
      ) : null}
      {error && <Callout variant="danger" description={error} />}
      {busy && job && <JobProgress job={job} label="Seleksi" onCancel={cancel} />}
      {current && (
        <section aria-label="Study seleksi" data-testid="study">
          <h4>Study {current.id} · {STATUS[current.status]}</h4>
          {current.contamination.length > 0 && <Callout variant="warning" description={`Run lama sudah menyentuh periode final (${current.contamination.join(', ')}): hasil final tidak sepenuhnya murni.`} />}
          <p className="note">Pengembangan {formatTime(current.development.start)} – {formatTime(current.development.end)} · kriteria disimpan {formatTime(current.criteria.saved_at)} · bobot {label(current.criteria.weights)}</p>
          {current.status === 'created' && <Button size="small" variant="primary" disabled={busy} onClick={() => execute(current)}>Jalankan study</Button>}
          <RankingView study={current} onLock={(c) => guard(() => api.lockStudy(current.id, c))} />
          {current.status === 'locked' && current.locked && (
            <p>Dikunci: {label(current.locked.params)} <Button size="small" variant="primary" disabled={busy} onClick={() => guard(() => api.evaluateFinal(current.id))}>Evaluasi final (hanya sekali)</Button></p>
          )}
          <FinalView study={current} />
          <Button size="extra-small" variant="secondary" onClick={() => showAudit(current)}>Tampilkan jejak audit</Button>
          {audit.length > 0 && <AuditView rows={audit} />}
        </section>
      )}
    </details>
  )
}
