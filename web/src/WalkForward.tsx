import { useState } from 'react'
import { api, type Dataset, type Day, type WalkForwardFold, type WalkForwardRun } from './api'
import { H, W } from './charts'
import { formatNumber, formatTime, parseUtc } from './format'
import { JobProgress } from './JobProgress'
import { useJob } from './jobs'
import { Button, Callout, Input, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui'
import { degradation, detectLeakage, sharpeBars } from './foldStats'

const num = (v: number | null | undefined, digits = 2) => formatNumber(v ?? null, digits)
const LOW_RATIO = 0.5

interface Props {
  dataset: Dataset; timeframe: string; day: Day; strategy: string
  params: Record<string, unknown>; config: Record<string, unknown>; start: string; end: string
  run: WalkForwardRun | null; onRun: (run: WalkForwardRun) => void; projectId?: string
}

/** Form to run a purged walk-forward on the strategy and range chosen in the backtest panel, plus its result. */
export function WalkForwardPanel({ dataset, timeframe, day, strategy, params, config, start, end, run, onRun, projectId }: Props) {
  const [folds, setFolds] = useState(3)
  const [ratio, setRatio] = useState(70)
  const [embargo, setEmbargo] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [note, setNote] = useState('')
  const { job, run: runJob, cancel } = useJob()

  async function go() {
    setBusy(true); setError(''); setNote('')
    try {
      const result = await runJob<WalkForwardRun>('walk-forward', {
        dataset_id: dataset.id, strategy, timeframe, params, config, ...day,
        start: parseUtc(start), end: parseUtc(end), n_folds: folds, train_ratio: ratio / 100, embargo_bars: embargo,
        ...(projectId ? { project_id: projectId } : {}),
      })
      if (result) onRun(result); else setNote('Walk-forward dibatalkan.')
    } catch (e) { setError((e as Error).message) }
    setBusy(false)
  }

  return (
    <details className="walk-forward"><summary>Walk-forward</summary>
      <label>Jumlah fold<Input size="small" type="number" min="1" max="50" step="1" value={folds} onChange={(e) => setFolds(Number(e.target.value))} /></label>
      <label>Porsi latih %<Input size="small" type="number" min="1" max="99" step="1" value={ratio} onChange={(e) => setRatio(Number(e.target.value))} /></label>
      <label>Embargo (bar)<Input size="small" type="number" min="0" step="1" value={embargo} onChange={(e) => setEmbargo(Number(e.target.value))} /></label>
      <small className="note">Rentang mengikuti kolom Dari/Sampai. Embargo = bar yang dilewati antara latih dan uji.</small>
      <Button size="small" variant="secondary" disabled={busy || !strategy || folds < 1 || ratio <= 0 || ratio >= 100 || embargo < 0} onClick={go}>
        {busy ? 'Menjalankan walk-forward…' : 'Jalankan walk-forward'}</Button>
      {busy && <JobProgress job={job} label="Walk-forward (2 run per fold)" onCancel={cancel} />}
      {note && <p className="note" role="status">{note}</p>}
      {error && <Callout variant="danger" description={error} />}
      {!run && !busy && !error && <p className="note">Belum ada hasil walk-forward.</p>}
    </details>
  )
}

export function WalkForwardView({ run }: { run: WalkForwardRun }) {
  const leaks = detectLeakage(run.folds, run.embargo_bars)
  const drift = degradation(run.folds)
  const bars = sharpeBars(run.folds)
  return (
    <div className="walk-forward-view" data-testid="wf-result">
      <h4>Walk-forward {run.strategy} · {run.symbol} {run.timeframe}</h4>
      <p className="note">{run.n_folds} fold · latih {Math.round(run.train_ratio * 100)}% · embargo {run.embargo_bars} bar · {formatTime(run.start)} – {formatTime(run.end)}</p>
      {!!leaks.length && <Callout variant="danger" title="Kebocoran batas" description={leaks.join('; ')} />}
      {run.embargo_bars === 0 && <Callout variant="warning" description="Embargo 0: label atau indikator yang melihat ke depan bisa merembes dari data latih ke data uji." />}
      {drift.ratio != null && drift.ratio < LOW_RATIO && <Callout variant="warning" description={`Uji di luar sampel jauh lebih lemah dari latih (rasio ${num(drift.ratio)}): kemungkinan overfit.`} />}
      <div className="stats">
        <div><small>Sharpe latih (rata-rata)</small><b>{num(drift.train)}</b></div>
        <div><small>Sharpe uji (rata-rata)</small><b>{num(drift.test)}</b></div>
        <div><small>Degradasi uji/latih</small><b data-testid="wf-degradation">{num(drift.ratio)}</b></div>
        <div><small>Trade uji (total)</small><b>{run.metrics.trades}</b></div>
        <div><small>Net profit uji</small><b>{num(run.metrics.net_profit)}</b></div>
      </div>
      {run.folds.length ? (
        <>
          {bars ? <SharpeChart geometry={bars} /> : <p className="note" data-testid="wf-no-sharpe">Sharpe tidak tersedia (terlalu sedikit hari bertransaksi per fold), grafik dilewati.</p>}
          <FoldTable folds={run.folds} />
        </>
      ) : <p className="note">Tidak ada fold.</p>}
      <a className="download" href={api.walkForwardCsvUrl(run.id)} download>Unduh CSV</a>
    </div>
  )
}

function SharpeChart({ geometry }: { geometry: NonNullable<ReturnType<typeof sharpeBars>> }) {
  return (
    <figure>
      <figcaption>Sharpe per fold: latih (biru) vs uji (oranye), {num(geometry.low)} … {num(geometry.high)}</figcaption>
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img" aria-label="Sharpe latih vs uji per fold" data-testid="wf-chart">
        <line x1="0" x2={W} y1={geometry.zero} y2={geometry.zero} stroke="currentColor" strokeOpacity="0.4" vectorEffect="non-scaling-stroke" />
        {geometry.bars.map((b) => (
          <rect key={`${b.fold}${b.part}`} x={b.x} y={b.y} width={b.width} height={b.height} fill={b.part === 'train' ? '#4e9af1' : '#f0a030'} data-part={b.part} />
        ))}
      </svg>
    </figure>
  )
}

function FoldTable({ folds }: { folds: WalkForwardFold[] }) {
  const cell = (f: WalkForwardFold, part: 'train' | 'test') => (
    <>
      <TableCell>{f[part].trades ?? '–'}</TableCell><TableCell>{num(f[part].net_profit)}</TableCell>
      <TableCell>{num(f[part].profit_factor)}</TableCell><TableCell>{num(f[part].sharpe)}</TableCell>
    </>
  )
  return (
    <Table aria-label="Hasil per fold">
      <TableHeader>
        <TableRow><TableHead>Fold</TableHead><TableHead>Latih</TableHead><TableHead>Uji</TableHead>
          <TableHead>Trade L</TableHead><TableHead>Net L</TableHead><TableHead>PF L</TableHead><TableHead>Sharpe L</TableHead>
          <TableHead>Trade U</TableHead><TableHead>Net U</TableHead><TableHead>PF U</TableHead><TableHead>Sharpe U</TableHead></TableRow>
      </TableHeader>
      <TableBody>
        {folds.map((f) => (
          <TableRow key={f.fold} data-testid="wf-fold-row">
            <TableCell>{f.fold}</TableCell>
            <TableCell>{formatTime(f.train_start_time).slice(0, 10)} – {formatTime(f.train_end_time).slice(0, 10)}</TableCell>
            <TableCell>{formatTime(f.test_start_time).slice(0, 10)} – {formatTime(f.test_end_time).slice(0, 10)}</TableCell>
            {cell(f, 'train')}{cell(f, 'test')}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}
