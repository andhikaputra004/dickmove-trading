import { useState } from 'react'
import { type Dataset, type Day, type SweepResult } from './api'
import { formatNumber, parseUtc } from './format'
import { JobProgress } from './JobProgress'
import { useJob } from './jobs'
import { Button, Callout, Dropdown } from './ui'
import { MAX_SWEEP, METRICS, gridSize, heatmapModel, parseValues, position, sweepWarnings, type MetricKey } from './sweepStats'

const NONE = '__none'
const num = (v: number | null | undefined, digits = 2) => formatNumber(v ?? null, digits)

/** A few values around the current one, as a starting point for the grid. */
function around(value: number): string {
  const round = (v: number) => Number(v.toPrecision(4))
  const set = Number.isInteger(value) ? [Math.max(1, Math.round(value / 2)), value, Math.round(value * 1.5)] : [value / 2, value, value * 1.5].map(round)
  return [...new Set(set)].join(', ')
}

interface Props {
  dataset: Dataset; timeframe: string; day: Day; strategy: string
  declared: Record<string, unknown>; params: Record<string, unknown>; config: Record<string, unknown>
  start: string; end: string; mode: string; study: string
  onRun: (result: SweepResult) => void; busy?: boolean; projectId?: string
}

/** Form for a one- or two-parameter grid. Every cell is a trial of the Study ID, so the DSR trial count follows by itself. */
export function SweepPanel({ dataset, timeframe, day, strategy, declared, params, config, start, end, mode, study, onRun, projectId }: Props) {
  const numeric = Object.entries(declared).filter(([, v]) => typeof v === 'number').map(([k]) => k)
  const [x, setX] = useState('')
  const [y, setY] = useState(NONE)
  const [xText, setXText] = useState<string | null>(null) // null = the suggested values
  const [yText, setYText] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [note, setNote] = useState('')
  const { job, run: runJob, cancel } = useJob()
  const xKey = numeric.includes(x) ? x : numeric[0] ?? ''
  const yKey = y !== NONE && y !== xKey && numeric.includes(y) ? y : NONE
  const suggest = (key: string) => (key ? around(Number(params[key] ?? declared[key])) : '')
  const xShown = xText ?? suggest(xKey), yShown = yText ?? suggest(yKey)
  const xs = parseValues(xShown)
  const ys = yKey === NONE ? { values: [], error: null } : parseValues(yShown)
  const size = xs.error || ys.error ? 0 : gridSize([xs.values.length, ...(yKey === NONE ? [] : [ys.values.length])])
  const reason = !numeric.length ? 'Strategi ini tidak punya parameter numerik.'
    : mode === 'locked' ? 'Mode locked hanya mengizinkan satu kali jalan: sweep tidak tersedia.'
    : !study.trim() ? 'Isi Study ID dulu: tiap kombinasi dicatat sebagai percobaan study.'
    : xs.error ?? ys.error ?? (size > MAX_SWEEP ? `Grid ${size} kombinasi melebihi batas ${MAX_SWEEP}.` : '')

  async function go() {
    setBusy(true); setError(''); setNote('')
    try {
      const result = await runJob<SweepResult>('sweep', {
        dataset_id: dataset.id, strategy, timeframe, params, config, ...day, start: parseUtc(start), end: parseUtc(end),
        research_mode: mode, study_id: study.trim(),
        axes: [{ param: xKey, values: xs.values }, ...(yKey === NONE ? [] : [{ param: yKey, values: ys.values }])],
        ...(projectId ? { project_id: projectId } : {}),
      })
      if (result) onRun(result); else setNote('Sweep dibatalkan; kombinasi yang sudah selesai tetap tercatat sebagai percobaan study.')
    } catch (e) { setError((e as Error).message) }
    setBusy(false)
  }

  const options = numeric.map((k) => ({ value: k, label: k }))
  return (
    <details className="sweep"><summary>Parameter sweep</summary>
      <span>Sumbu X (kolom)<Dropdown label="Parameter sumbu X" value={xKey} options={options} onChange={(k) => { setX(k); setXText(null) }} /></span>
      <label>Nilai X<input className="plain" aria-label="Nilai X" value={xShown} onChange={(e) => setXText(e.target.value)} /></label>
      <span>Sumbu Y (baris)<Dropdown label="Parameter sumbu Y" value={yKey} options={[{ value: NONE, label: '(tanpa sumbu kedua)' }, ...options.filter((o) => o.value !== xKey)]} onChange={(k) => { setY(k); setYText(null) }} /></span>
      {yKey !== NONE && <label>Nilai Y<input className="plain" aria-label="Nilai Y" value={yShown} onChange={(e) => setYText(e.target.value)} /></label>}
      <small className="note" data-testid="sweep-size">{size} kombinasi (batas {MAX_SWEEP}) · menambah hingga {size} percobaan pada study {study.trim() || '(belum diisi)'}.</small>
      <Button size="small" variant="secondary" disabled={busy || !strategy || !!reason} title={reason || undefined} onClick={go}>{busy ? 'Menjalankan sweep…' : 'Jalankan sweep'}</Button>
      {reason && <small className="note" data-testid="sweep-reason">{reason}</small>}
      {busy && <JobProgress job={job} label={`Sweep (${size} run)`} onCancel={cancel} />}
      {note && <p className="note" role="status">{note}</p>}
      {error && <Callout variant="danger" description={error} />}
    </details>
  )
}

const hsl = (t: number) => `hsl(${Math.round(t * 120)} 45% 30%)`

/** Heatmap of one metric over the grid; the best cell is starred and the overfitting warnings sit above it. */
export function SweepView({ result, metric, onMetric, onOpen }: { result: SweepResult; metric: MetricKey; onMetric?: (m: MetricKey) => void; onOpen: (runId: string) => void }) {
  const map = heatmapModel(result, metric)
  const warnings = sweepWarnings(result, metric)
  const best = map.best && map.grid[map.best.row][map.best.col]!
  const [x, y] = result.axes
  const label = METRICS.find((m) => m.key === metric)!.label
  return (
    <div className="sweep-view" data-testid="sweep-result">
      <h4>Sweep {result.strategy} · study {result.study_id}</h4>
      {onMetric && <span>Metrik<Dropdown label="Metrik heatmap" value={metric} options={METRICS.map((m) => ({ value: m.key, label: m.label }))} onChange={(k) => onMetric(k as MetricKey)} /></span>}
      <div className="stats">
        <div><small>Percobaan study (n_trials)</small><b data-testid="sweep-trials">{result.n_trials}</b></div>
        <div><small>Ditambah sweep ini</small><b>{result.n_trials - result.trials_before}</b></div>
        <div><small>Kombinasi</small><b>{result.grid_size - result.failed}/{result.grid_size}</b></div>
        {best && <div><small>DSR sel terbaik</small><b data-testid="sweep-best-dsr">{num(best.cell.dsr)}</b></div>}
      </div>
      {!best && <p className="note" data-testid="sweep-no-best">Tidak ada sel dengan nilai {label} (terlalu sedikit hari bertransaksi?). Pilih metrik lain.</p>}
      {!!warnings.length && <Callout variant="warning" title="Peringatan overfitting" description={warnings.join(' ')} />}
      <figure>
        <figcaption>{label} · kolom {x.param}{y ? `, baris ${y.param}` : ''} · ★ = terbaik · klik sel untuk membuka run</figcaption>
        <table className="heatmap" aria-label="Heatmap sweep">
          <thead><tr><th scope="col">{y ? `${y.param} \\ ${x.param}` : x.param}</th>{map.cols.map((c) => <th scope="col" key={c}>{c}</th>)}</tr></thead>
          <tbody>
            {map.rows.map((row, r) => (
              <tr key={String(row)}>
                <th scope="row">{row ?? '–'}</th>
                {map.cols.map((col, c) => {
                  const entry = map.grid[r][c]
                  const isBest = map.best?.row === r && map.best.col === c
                  const failed = entry?.cell.error
                  return (
                    <td key={col} data-testid="sweep-cell" data-best={isBest || undefined} data-x={col} data-y={row ?? undefined} className={isBest ? 'best' : ''}
                      style={entry?.value != null ? { background: hsl(position(map, entry.value)) } : undefined}
                      title={failed ?? (entry?.cell.dsr != null ? `DSR ${num(entry.cell.dsr)}` : 'DSR tidak tersedia')}>
                      {entry?.cell.run_id ? (
                        <button type="button" className="cell-button" onClick={() => onOpen(entry.cell.run_id!)}>{isBest ? '★ ' : ''}{entry.value == null ? '–' : num(entry.value)}</button>
                      ) : failed ? 'gagal' : '–'}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </figure>
    </div>
  )
}
