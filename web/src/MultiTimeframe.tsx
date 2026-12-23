import { useEffect, useState } from 'react'
import type { Dataset, Day, MultiTimeframeResult } from './api'
import { formatNumber, parseUtc } from './format'
import { JobProgress } from './JobProgress'
import { useJob } from './jobs'
import { MTF_DEFAULT, MTF_PRESETS, MTF_TIMEFRAMES, sortTimeframes, TIMEFRAME_SECONDS, type TimeframeCode } from './timeframes'
import { Button, Callout, CheckBoxItem, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui'

const num = (v: number | null | undefined, digits = 2) => formatNumber(v ?? null, digits)
const percent = (v: number | null | undefined, digits = 2) => (v == null ? '–' : `${formatNumber(v, digits)}%`)

export function allowedTimeframes(baseSeconds: number): TimeframeCode[] {
  const floor = Math.min(baseSeconds, TIMEFRAME_SECONDS.D1)
  return MTF_TIMEFRAMES.filter((tf) => TIMEFRAME_SECONDS[tf] >= floor)
}

interface Props {
  dataset: Dataset
  day: Day
  strategy: string
  params: Record<string, unknown>
  config: Record<string, unknown>
  start: string
  end: string
  mode: string
  study: string
  result: MultiTimeframeResult | null
  onRun: (result: MultiTimeframeResult) => void
  projectId?: string
}

/** Form to run one strategy across multiple timeframes in a cancellable background job. */
export function MultiTimeframePanel({ dataset, day, strategy, params, config, start, end, mode, study, result, onRun, projectId }: Props) {
  const allowed = allowedTimeframes(dataset.base_seconds)
  const initial = () => {
    const picked = MTF_DEFAULT.filter((tf) => allowed.includes(tf))
    return picked.length ? picked : allowed.slice(0, 3)
  }
  const [selected, setSelected] = useState<TimeframeCode[]>(initial)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [note, setNote] = useState('')
  const { job, run: runJob, cancel } = useJob()

  useEffect(() => {
    setSelected((prev) => {
      const kept = prev.filter((tf) => allowed.includes(tf))
      return kept.length ? kept : initial()
    })
  }, [dataset.id, dataset.base_seconds])

  const toggle = (tf: TimeframeCode, on: boolean) =>
    setSelected((prev) => sortTimeframes(on ? [...prev, tf] : prev.filter((item) => item !== tf)))

  const applyPreset = (tfs: readonly TimeframeCode[]) =>
    setSelected(sortTimeframes(tfs.filter((tf) => allowed.includes(tf))))

  const reason = mode === 'locked' ? 'Mode locked hanya mengizinkan satu kali jalan: uji multi-timeframe tidak tersedia.'
    : mode === 'strict' && !study.trim() ? 'Mode strict wajib memakai Study ID.'
    : !selected.length ? 'Pilih minimal satu timeframe.' : ''

  async function go() {
    setBusy(true); setError(''); setNote('')
    try {
      const out = await runJob<MultiTimeframeResult>('multi-timeframe', {
        dataset_id: dataset.id, strategy, timeframes: selected, params, config, ...day,
        start: parseUtc(start), end: parseUtc(end), research_mode: mode,
        ...(study.trim() ? { study_id: study.trim() } : {}),
        ...(projectId ? { project_id: projectId } : {}),
      })
      if (out) onRun(out); else setNote('Uji multi-timeframe dibatalkan; timeframe yang sudah selesai tetap tersimpan.')
    } catch (e) { setError((e as Error).message) }
    setBusy(false)
  }

  return (
    <details className="multi-timeframe"><summary>Multi-timeframe</summary>
      <div className="mtf-presets">
        {MTF_PRESETS.map((preset) => (
          <Button key={preset.label} size="extra-small" variant="secondary" disabled={busy}
            onClick={() => applyPreset(preset.timeframes)}>{preset.label}</Button>
        ))}
      </div>
      <div className="mtf-grid" role="group" aria-label="Pilihan timeframe">
        {MTF_TIMEFRAMES.map((tf) => {
          const ok = allowed.includes(tf)
          return (
            <CheckBoxItem key={tf} label={tf} checked={selected.includes(tf)} disabled={busy || !ok}
              onChange={(on) => toggle(tf, on)} />
          )
        })}
      </div>
      <small className="note" data-testid="mtf-selected">
        {selected.length} timeframe dipilih ({selected.join(', ') || '–'})
        {study.trim() ? ` · study ${study.trim()}` : ''}.
      </small>
      <Button size="small" variant="secondary" disabled={busy || !strategy || !!reason} title={reason || undefined} onClick={go}>
        {busy ? 'Menjalankan multi-timeframe…' : 'Jalankan multi-timeframe'}
      </Button>
      {reason && <small className="note" data-testid="mtf-reason">{reason}</small>}
      {busy && <JobProgress job={job} label={job?.progress.message || `Multi-timeframe (${selected.length} TF)`} onCancel={cancel} />}
      {note && <p className="note" role="status">{note}</p>}
      {error && <Callout variant="danger" description={error} />}
      {!result && !busy && !error && <p className="note">Belum ada hasil multi-timeframe.</p>}
    </details>
  )
}

/** Per-timeframe comparison table with HTF metadata, inline errors, and open/compare actions. */
export function MultiTimeframeView({ result, onOpen, onCompare }: {
  result: MultiTimeframeResult
  onOpen: (runId: string) => void
  onCompare?: (runIds: string[]) => void
}) {
  const okIds = result.rows.map((r) => r.run_id).filter((id): id is string => !!id)
  const compareIds = okIds.slice(0, 4)
  return (
    <div className="mtf-view" data-testid="mtf-result">
      <div className="row">
        <h4>Multi-timeframe {result.strategy} · {result.symbol}</h4>
        {onCompare && compareIds.length >= 2 && (
          <Button size="extra-small" variant="secondary" onClick={() => onCompare(compareIds)}>
            Bandingkan ({compareIds.length})
          </Button>
        )}
      </div>
      <div className="stats">
        <div><small>Berhasil</small><b data-testid="mtf-succeeded">{result.succeeded}/{result.rows.length}</b></div>
        {result.failed > 0 && <div><small>Gagal</small><b className="loss" data-testid="mtf-failed">{result.failed}</b></div>}
        {result.study_id && result.n_trials != null && (
          <div><small>Percobaan study ({result.study_id})</small><b data-testid="mtf-trials">{result.n_trials}</b></div>
        )}
      </div>
      {result.failed > 0 && (
        <Callout variant="warning" description={`${result.failed} timeframe gagal dijalankan (mis. timeframe lebih besar daripada HTF yang diminta strategi).`} />
      )}
      <Table aria-label="Perbandingan multi-timeframe">
        <TableHeader>
          <TableRow>
            <TableHead>Timeframe</TableHead>
            <TableHead>HTF</TableHead>
            <TableHead>Return %</TableHead>
            <TableHead>Sharpe (MTM)</TableHead>
            <TableHead>Max DD %</TableHead>
            <TableHead>PF</TableHead>
            <TableHead>Trade</TableHead>
            <TableHead>Aksi</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {result.rows.map((row) => row.status === 'error' ? (
            <TableRow key={row.timeframe} data-testid="mtf-row" data-timeframe={row.timeframe} data-status="error">
              <TableCell><b>{row.timeframe}</b></TableCell>
              <TableCell colSpan={7} className="loss mtf-error" data-testid="mtf-row-error">{row.error ?? 'Gagal dijalankan.'}</TableCell>
            </TableRow>
          ) : (
            <TableRow key={row.timeframe} data-testid="mtf-row" data-timeframe={row.timeframe} data-status="ok">
              <TableCell><b>{row.timeframe}</b></TableCell>
              <TableCell data-testid={`mtf-htf-${row.timeframe}`}>{row.higher_timeframes.length ? row.higher_timeframes.join(', ') : '–'}</TableCell>
              <TableCell className={(row.return_pct ?? 0) >= 0 ? 'win' : 'loss'}>{percent(row.return_pct)}</TableCell>
              <TableCell>{num(row.sharpe)}</TableCell>
              <TableCell>{percent(row.max_drawdown, 1)}</TableCell>
              <TableCell>{num(row.profit_factor)}</TableCell>
              <TableCell>{row.trades ?? '–'}</TableCell>
              <TableCell>
                {row.run_id && <Button size="extra-small" variant="secondary" onClick={() => onOpen(row.run_id!)}>Lihat</Button>}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}
