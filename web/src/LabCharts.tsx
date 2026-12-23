import type { Candle, LabFold, LabPopulation } from './api'
import { formatNumber, formatPrice, formatTime } from './format'

const WIDTH = 640

/** Train and test stretches of every fold on one time axis; the sealed holdout is what lies to the right. */
export function FoldDiagram({ folds, holdoutStart, holdoutEnd }: { folds: LabFold[]; holdoutStart: number; holdoutEnd: number }) {
  if (!folds.length) return null
  const from = folds[0].train_start
  const x = (t: number) => 40 + ((t - from) / (holdoutEnd - from)) * (WIDTH - 48)
  const height = folds.length * 16 + 34
  return (
    <figure className="lab-figure">
      <figcaption>Fold kronologis <span className="key train" />train (hanya cek kelayakan) <span className="key test" />uji <span className="key sealed" />holdout disegel</figcaption>
      <svg viewBox={`0 0 ${WIDTH} ${height}`} role="img" aria-label="Diagram fold" data-testid="fold-diagram">
        {folds.map((f, i) => (
          <g key={f.fold}>
            <text x="0" y={i * 16 + 12}>F{f.fold}</text>
            <rect className="train" x={x(f.train_start)} y={i * 16 + 3} width={x(f.train_end) - x(f.train_start)} height="10" rx="2"><title>Train {formatTime(f.train_start)} – {formatTime(f.train_end)}</title></rect>
            <rect className="test" x={x(f.test_start)} y={i * 16 + 3} width={x(f.test_end) - x(f.test_start)} height="10" rx="2"><title>Uji {formatTime(f.test_start)} – {formatTime(f.test_end)}</title></rect>
          </g>
        ))}
        <rect className="sealed" x={x(holdoutStart)} y="0" width={x(holdoutEnd) - x(holdoutStart)} height={height - 20}><title>Disegel dari {formatTime(holdoutStart)}</title></rect>
        <text x="40" y={height - 4}>{formatTime(from).slice(0, 10)}</text>
        <text x={x(holdoutStart)} y={height - 4} textAnchor="middle">{formatTime(holdoutStart).slice(0, 10)}</text>
      </svg>
    </figure>
  )
}

/** Running sum of the paired daily difference: one series, zero line, value per day on hover. */
export function CumulativeDiff({ days }: { days: { session_date: string; bp: number }[] }) {
  if (days.length < 2) return null
  let sum = 0
  const points = days.map((d) => ({ ...d, total: (sum += d.bp) }))
  const low = Math.min(0, ...points.map((p) => p.total)), high = Math.max(0, ...points.map((p) => p.total))
  const span = high - low || 1
  const x = (i: number) => 56 + (i / (points.length - 1)) * (WIDTH - 64)
  const y = (v: number) => 8 + ((high - v) / span) * 104
  return (
    <figure className="lab-figure">
      <figcaption>Selisih kumulatif BOS − kontrol (bp modal), per hari perdagangan uji</figcaption>
      <svg viewBox={`0 0 ${WIDTH} 136`} role="img" aria-label="Selisih kumulatif harian" data-testid="diff-chart">
        <line className="axis" x1="56" x2={WIDTH - 8} y1={y(0)} y2={y(0)} />
        {[high, 0, low].filter((v, i, all) => all.indexOf(v) === i).map((v) => <text key={v} x="50" y={y(v) + 3} textAnchor="end">{formatNumber(v, 0)}</text>)}
        <polyline className="series" points={points.map((p, i) => `${x(i)},${y(p.total)}`).join(' ')} />
        {points.map((p, i) => <circle key={i} className="hit" cx={x(i)} cy={y(p.total)} r="6"><title>{p.session_date}: {formatNumber(p.bp, 1)} bp, kumulatif {formatNumber(p.total, 1)} bp</title></circle>)}
        <text x="56" y="130">{points[0].session_date}</text>
        <text x={WIDTH - 8} y="130" textAnchor="end">{points[points.length - 1].session_date}</text>
      </svg>
    </figure>
  )
}

/** M15 candles up to a moment, with the levels the opportunity was judged against. */
export function SetupChart({ candles, levels }: { candles: Candle[]; levels: { label: string; value: number | null | undefined }[] }) {
  if (!candles.length) return <p className="note">Candle tidak tersedia.</p>
  const lines = levels.filter((l): l is { label: string; value: number } => l.value != null)
  const high = Math.max(...candles.map((c) => c.high), ...lines.map((l) => l.value))
  const low = Math.min(...candles.map((c) => c.low), ...lines.map((l) => l.value))
  const span = high - low || 1
  const step = (WIDTH - 130) / candles.length
  const y = (v: number) => 8 + ((high - v) / span) * 164
  // labels of levels that sit close together are pushed apart; the lines stay where the prices are
  const order = lines.map((_, i) => i).sort((a, b) => y(lines[a].value) - y(lines[b].value))
  const labelY: number[] = []
  order.reduce((previous, i) => (labelY[i] = Math.max(y(lines[i].value) + 3, previous + 11)), -Infinity)
  return (
    <svg viewBox={`0 0 ${WIDTH} 228`} role="img" aria-label="Candle M15 peluang" data-testid="setup-chart">
      {candles.map((c, i) => {
        const x = i * step + step / 2
        return (
          <g key={c.timestamp} className={c.close >= c.open ? 'up' : 'down'}>
            <title>{formatTime(c.timestamp)} O {formatPrice(c.open)} H {formatPrice(c.high)} L {formatPrice(c.low)} C {formatPrice(c.close)}</title>
            <line x1={x} x2={x} y1={y(c.high)} y2={y(c.low)} />
            <rect x={x - step * 0.3} width={step * 0.6} y={y(Math.max(c.open, c.close))} height={Math.max(1, y(Math.min(c.open, c.close)) - y(Math.max(c.open, c.close)))} />
          </g>
        )
      })}
      {lines.map((l, i) => (
        <g key={l.label} className={`level level-${i}`}>
          <line x1="0" x2={WIDTH - 126} y1={y(l.value)} y2={y(l.value)} />
          <text x={WIDTH - 122} y={labelY[i]}>{l.label} {formatPrice(l.value)}</text>
        </g>
      ))}
    </svg>
  )
}

/** Which days the estimate is about, next to every place that shows it. Older results did not record it. */
export function Population({ of }: { of?: LabPopulation }) {
  if (!of) return <p className="note" data-testid="population">Populasi estimasi tidak tercatat (hasil metode lama).</p>
  const n = (v: number | null) => formatNumber(v, 2)
  return (
    <p className="note" data-testid="population">
      Hari: total {of.days_total} · dipakai {of.days_used} · dikecualikan {of.days_excluded} · rerata semua hari {n(of.mean_all_bp)} bp · rerata hari dipakai {n(of.mean_used_bp)} bp
      {of.fallback && ' · FALLBACK: tidak ada rentang cukup panjang, Δ = rerata semua hari, tanpa CI'}
    </p>
  )
}
