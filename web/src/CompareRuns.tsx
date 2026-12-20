import { useEffect, useState } from 'react'
import { api, type Metrics, type Run, type XRay } from './api'
import { overlaySeries, regimeGeometry, H, PALETTE, W } from './charts'
import { formatNumber, formatTime } from './format'
import { Episodes } from './ValidationPanel'
import { Button, Callout, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui'

const num = (value: number | null | undefined, digits = 2) => formatNumber(value ?? null, digits)
const pct = (value: number | null | undefined, digits = 2) => (value == null ? '–' : `${formatNumber(value, digits)}%`)
const frac = (value: number | null | undefined, digits = 2) => (value == null ? '–' : `${formatNumber(value * 100, digits)}%`)

/** One row per figure, one cell per run. Runs made before engine v3 have no MTM figures: those show a dash. */
export function compareRows(runs: Run[]): [string, string[]][] {
  const each = (pick: (m: Metrics, r: Run) => string): string[] => runs.map((r) => pick(r.metrics, r))
  return [
    ['Net profit', each((m) => num(m.net_profit))], ['Total return', each((m) => pct(m.total_return_percent))],
    ['Max drawdown', each((m) => pct(m.max_drawdown_percent, 1))], ['Sharpe (MTM)', each((m) => num(m.sharpe))],
    ['Sortino', each((m) => num(m.sortino))], ['VaR 95%', each((m) => frac(m.var_95))], ['CVaR 95%', each((m) => frac(m.cvar_95))],
    ['Profit factor', each((m) => num(m.profit_factor))], ['Win rate', each((m) => pct(m.win_rate, 1))],
    ['Trade', each((m) => String(m.trades))], ['Stop-out', each((_, r) => (r.stop_outs ? String(r.stop_outs.length) : r.engine_version ? '0' : '–'))],
  ]
}

const runName = (r: Run) => `${r.strategy} ${r.symbol} ${r.timeframe}${r.part ? ` ${r.part}` : ''}`

/** 2-4 runs chosen from the history, side by side: metrics, equity overlay, portfolio X-Ray and correlation regime. */
export function CompareRuns({ ids, onClose }: { ids: string[]; onClose: () => void }) {
  const [runs, setRuns] = useState<Run[] | null>(null)
  const [xray, setXray] = useState<XRay | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const key = ids.join(',')

  useEffect(() => {
    let live = true
    setRuns(null); setXray(null); setError('')
    Promise.all(ids.map((id) => api.run(id))).then((r) => live && setRuns(r)).catch((e: Error) => live && setError(e.message))
    return () => { live = false }
  }, [key])

  async function portfolio() {
    setBusy(true); setError('')
    try { setXray(await api.xray(ids)) } catch (e) { setError((e as Error).message) }
    setBusy(false)
  }

  return (
    <section className="compare-runs" aria-label="Bandingkan run">
      <div className="row">
        <h3>Bandingkan {ids.length} run</h3>
        <Button size="small" variant="secondary" onClick={onClose}>Tutup</Button>
        <Button size="small" variant="primary" disabled={busy || !runs} onClick={portfolio}>{busy ? 'Menghitung…' : 'Portfolio X-Ray & Korelasi'}</Button>
      </div>
      {error && <Callout variant="danger" description={error} />}
      {!runs && !error && <p className="note">Memuat run…</p>}
      {runs && <CompareView runs={runs} />}
      {xray && <XRayView xray={xray} />}
    </section>
  )
}

export function CompareView({ runs }: { runs: Run[] }) {
  const overlay = overlaySeries(runs)
  return (
    <>
      <Table className="compare" aria-label="Perbandingan run">
        <TableHeader><TableRow><TableHead />{runs.map((r, i) => <TableHead key={r.id}><span className="swatch" style={{ background: PALETTE[i % PALETTE.length] }} />{runName(r)}</TableHead>)}</TableRow></TableHeader>
        <TableBody>
          {compareRows(runs).map(([label, cells]) => (
            <TableRow key={label}><TableCell>{label}</TableCell>{cells.map((c, i) => <TableCell key={i} data-testid={`${i}-${label}`}>{c}</TableCell>)}</TableRow>
          ))}
        </TableBody>
      </Table>
      {overlay && (
        <figure>
          <figcaption>Overlay equity (100 = modal awal): {num(overlay.low)} … {num(overlay.high)}</figcaption>
          <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img" aria-label="Overlay equity" data-testid="overlay">
            {overlay.lines.map((l) => <polyline key={l.id} points={l.points} fill="none" stroke={l.color} strokeWidth="1.5" vectorEffect="non-scaling-stroke" />)}
          </svg>
        </figure>
      )}
    </>
  )
}

/** Correlation as a colour scale: red = move together, blue = move apart, grey = no reading. */
const shade = (value: number | null) => (value == null ? 'rgba(128,128,128,.25)' : value >= 0 ? `rgba(217,83,79,${(0.12 + 0.6 * value).toFixed(2)})` : `rgba(78,154,241,${(0.12 + 0.6 * -value).toFixed(2)})`)

export function XRayView({ xray: x }: { xray: XRay }) {
  const regime = regimeGeometry(x.regime.timeline, x.regime.enter, x.regime.exit)
  const m = x.metrics
  return (
    <div className="xray" aria-label="Portfolio X-Ray">
      <h4>Portfolio X-Ray</h4>
      <p className="note">{x.alignment.days} hari bersama ({formatTime(x.alignment.start).slice(0, 10)} – {formatTime(x.alignment.end).slice(0, 10)}), inner join tanpa isi ulang; bobot sama rata kecuali diubah.</p>
      <div className="stats">
        <div><small>Sharpe (MTM)</small><b data-testid="xray-sharpe">{num(m.sharpe)}</b></div>
        <div><small>Sortino</small><b>{num(m.sortino)}</b></div>
        <div><small>VaR / CVaR 95%</small><b data-testid="xray-var">{frac(m.var_95)} / {frac(m.cvar_95)}</b></div>
        <div><small>VaR / CVaR 99%</small><b>{frac(m.var_99)} / {frac(m.cvar_99)}</b></div>
        <div><small>Volatilitas tahunan</small><b>{frac(x.volatility.portfolio_annual, 1)}</b></div>
        <div><small>N efektif (1/HHI)</small><b data-testid="effective-n">{num(x.concentration.effective_n)}</b></div>
        <div><small>Rasio diversifikasi</small><b>{num(x.concentration.diversification_ratio)}</b></div>
      </div>
      <Table aria-label="Konsentrasi">
        <TableHeader><TableRow><TableHead>Run</TableHead><TableHead>Bobot</TableHead><TableHead>Kontribusi risiko</TableHead><TableHead>Vol. tahunan</TableHead></TableRow></TableHeader>
        <TableBody>
          {x.labels.map((label, i) => (
            <TableRow key={i}><TableCell>{label}</TableCell><TableCell>{frac(x.weights[i], 1)}</TableCell><TableCell>{frac(x.concentration.risk_contribution?.[i], 1)}</TableCell><TableCell>{frac(x.volatility.runs_annual[i], 1)}</TableCell></TableRow>
          ))}
        </TableBody>
      </Table>
      <h4>Matriks korelasi</h4>
      <Table aria-label="Matriks korelasi" className="matrix">
        <TableHeader><TableRow><TableHead />{x.correlation.labels.map((l, i) => <TableHead key={i}>{l}</TableHead>)}</TableRow></TableHeader>
        <TableBody>
          {x.correlation.matrix.map((row, i) => (
            <TableRow key={i}><TableCell>{x.correlation.labels[i]}</TableCell>{row.map((v, j) => <TableCell key={j} style={{ background: shade(v) }} data-testid={`corr-${i}-${j}`}>{num(v)}</TableCell>)}</TableRow>
          ))}
        </TableBody>
      </Table>
      <h4>Rezim korelasi ({x.regime.detector})</h4>
      <p className="note" data-testid="regime-now">
        {x.regime.crowded_now ? 'Sekarang: semua pair bergerak searah (crowded).' : 'Sekarang: normal.'} Crowded {frac(x.regime.crowded_share, 0)} dari waktu; masuk di skor ≥ {x.regime.enter}, keluar di &lt; {x.regime.exit}; jendela {x.regime.window} hari.
      </p>
      {regime && (
        <figure>
          <figcaption>Skor rezim 0–1 (area merah = crowded)</figcaption>
          <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img" aria-label="Timeline rezim korelasi" data-testid="regime">
            {regime.spans.map((s, i) => <rect key={i} x={s.x} y={0} width={s.width} height={H} fill="#d9534f" fillOpacity="0.25" />)}
            <line x1={0} x2={W} y1={regime.enterY} y2={regime.enterY} stroke="#d9534f" strokeDasharray="6 4" vectorEffect="non-scaling-stroke" />
            <line x1={0} x2={W} y1={regime.exitY} y2={regime.exitY} stroke="#888" strokeDasharray="6 4" vectorEffect="non-scaling-stroke" />
            <polyline points={regime.line} fill="none" stroke="#4e9af1" strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
          </svg>
        </figure>
      )}
      <Episodes episodes={x.drawdown_episodes} />
    </div>
  )
}
