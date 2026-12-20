import { useState } from 'react'
import { api, type CostSensitivity, type Episode, type Failed, type MonteCarlo, type Run, type Validation } from './api'
import { fanGeometry, H, W } from './charts'
import { formatNumber, formatTime } from './format'
import { JobProgress } from './JobProgress'
import { useJob } from './jobs'
import { Button, Callout, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui'

const num = (value: number | null | undefined, digits = 2) => formatNumber(value ?? null, digits)
const pct = (value: number | null | undefined, digits = 1) => (value == null ? '–' : `${formatNumber(value * 100, digits)}%`)
const failed = (part: unknown): part is Failed => !!part && typeof part === 'object' && 'error' in part
const SOURCE = { request: 'dari permintaan', study: 'dari study', default: 'bawaan: 1 percobaan' } as const

/** Statistical validation and cost sensitivity of one stored run. The run's earlier validation is shown at once. */
export function ValidationPanel({ run }: { run: Run }) {
  const [validation, setValidation] = useState<Validation | null>(run.validation ?? null)
  const [cost, setCost] = useState<CostSensitivity | null>(null)
  const [busy, setBusy] = useState<'validate' | 'cost' | null>(null)
  const [error, setError] = useState('')
  const { job, run: runJob, cancel } = useJob()

  async function go(kind: 'validate' | 'cost') {
    setBusy(kind); setError('')
    try {
      if (kind === 'validate') setValidation(await api.validate(run.id))
      else {
        const result = await runJob<CostSensitivity>('cost-sensitivity', { run_id: run.id })
        if (result) setCost(result); else setError('Sensitivitas biaya dibatalkan.')
      }
    } catch (e) { setError((e as Error).message) }
    setBusy(null)
  }

  return (
    <details open className="validation"><summary>Validasi statistik dan sensitivitas biaya</summary>
      <div className="row">
        <Button size="small" variant="secondary" disabled={busy !== null} onClick={() => go('validate')}>{busy === 'validate' ? 'Menguji…' : 'Uji Validasi Statistik'}</Button>
        <Button size="small" variant="secondary" disabled={busy !== null} onClick={() => go('cost')}>{busy === 'cost' ? 'Menguji…' : 'Uji Sensitivitas Biaya'}</Button>
      </div>
      {busy === 'cost' && <JobProgress job={job} label="Sensitivitas biaya" onCancel={cancel} />}
      {error && <Callout variant="danger" description={error} />}
      {validation && <ValidationView validation={validation} />}
      {cost && <CostView cost={cost} />}
      {run.metrics.drawdown_episodes && <Episodes episodes={run.metrics.drawdown_episodes} />}
    </details>
  )
}

export function ValidationView({ validation: v }: { validation: Validation }) {
  const mc = v.monte_carlo, boot = v.bootstrap
  return (
    <div className="validation-view">
      <div className="stats" aria-label="Hasil validasi">
        <div><small>DSR</small><b data-testid="DSR">{pct(v.dsr)}</b></div>
        <div><small>PSR</small><b data-testid="PSR">{pct(v.psr)}</b></div>
        <div><small>Percobaan (n)</small><b data-testid="n_trials">{v.n_trials}</b></div>
        {!failed(boot) && <div><small>Sharpe CI {pct(boot.confidence, 0)}</small><b data-testid="Bootstrap CI">{num(boot.ci_lower)} … {num(boot.ci_upper)}</b></div>}
        {!failed(boot) && <div><small>P(Sharpe &gt; 0)</small><b data-testid="prob_positive">{pct(boot.prob_positive, 0)}</b></div>}
        {!failed(mc) && <div><small>p-value Sharpe (MC)</small><b data-testid="p_value_sharpe">{num(mc.p_value_sharpe, 3)}</b></div>}
        {!failed(mc) && <div><small>p-value Max DD (MC)</small><b data-testid="p_value_max_dd">{num(mc.p_value_max_dd, 3)}</b></div>}
      </div>
      <p className="note">DSR memakai n = {v.n_trials} percobaan ({SOURCE[v.n_trials_source]}); {v.daily_observations} pengamatan harian.</p>
      {failed(boot) && <Callout variant="warning" description={`Bootstrap: ${boot.error}`} />}
      {failed(mc) ? <Callout variant="warning" description={`Monte Carlo: ${mc.error}`} /> : <FanChart mc={mc} />}
    </div>
  )
}

/** Monte Carlo shuffles of the trade order: the 5-95% band, the 25-75% band and the median equity path. */
export function FanChart({ mc }: { mc: MonteCarlo }) {
  const fan = fanGeometry(mc.equity_paths)
  if (!fan) return null
  return (
    <figure>
      <figcaption>Monte Carlo ({mc.n_simulations} acakan, {mc.n_trades} trade): ekuitas p5–p95, {num(fan.low, 0)} … {num(fan.high, 0)}</figcaption>
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img" aria-label="Fan chart Monte Carlo" data-testid="fan-chart">
        <polygon points={fan.outer} fill="#4e9af1" fillOpacity="0.18" data-band="p5-p95" />
        <polygon points={fan.inner} fill="#4e9af1" fillOpacity="0.32" data-band="p25-p75" />
        <polyline points={fan.median} fill="none" stroke="#4e9af1" strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
      </svg>
    </figure>
  )
}

export function Episodes({ episodes }: { episodes: Episode[] }) {
  if (!episodes.length) return <p className="note">Tidak ada episode drawdown.</p>
  return (
    <>
      <h4>Episode drawdown terdalam</h4>
      <Table aria-label="Episode drawdown">
        <TableHeader><TableRow><TableHead>Mulai</TableHead><TableHead>Dasar</TableHead><TableHead>Pulih</TableHead><TableHead>Dalam</TableHead><TableHead>Hari</TableHead></TableRow></TableHeader>
        <TableBody>
          {episodes.map((e) => (
            <TableRow key={e.start}>
              <TableCell>{formatTime(e.start).slice(0, 10)}</TableCell><TableCell>{formatTime(e.trough).slice(0, 10)}</TableCell>
              <TableCell>{e.recovery == null ? 'belum' : formatTime(e.recovery).slice(0, 10)}</TableCell>
              <TableCell className="loss">{num(-e.depth_pct)}%</TableCell><TableCell>{e.duration_bars}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </>
  )
}

export function CostView({ cost }: { cost: CostSensitivity }) {
  const swapOff = cost.scenarios.some((s) => !s.swap)
  return (
    <>
      <h4>Sensitivitas biaya</h4>
      <p className="note" data-testid="break-even">
        {cost.break_even_multiplier == null ? 'Break-even: tidak tercapai dalam jangkauan, atau run ini tanpa biaya.' : `Break-even: laba bersih nol pada biaya ×${num(cost.break_even_multiplier)}.`}
      </p>
      <Table aria-label="Sensitivitas biaya">
        <TableHeader><TableRow><TableHead>Biaya</TableHead>{swapOff && <TableHead>Swap</TableHead>}<TableHead>Net</TableHead><TableHead>PF</TableHead><TableHead>Sharpe</TableHead><TableHead>Stop-out</TableHead></TableRow></TableHeader>
        <TableBody>
          {cost.scenarios.map((s, i) => (
            <TableRow key={i}>
              <TableCell>{num(s.multiplier, 1)}×</TableCell>{swapOff && <TableCell>{s.swap ? 'aktif' : 'nol'}</TableCell>}
              <TableCell className={s.metrics.net_profit > 0 ? 'win' : 'loss'}>{num(s.metrics.net_profit)}</TableCell>
              <TableCell>{num(s.metrics.profit_factor)}</TableCell><TableCell>{num(s.metrics.sharpe)}</TableCell><TableCell>{s.stop_outs}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </>
  )
}
