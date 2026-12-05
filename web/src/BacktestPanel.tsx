import { useEffect, useState } from 'react'
import { api, type Dataset, type Day, type Run, type RunSummary, type ScriptInfo } from './api'
import { formatNumber, formatTime, parseUtc } from './format'
import { ParamsForm } from './ParamsForm'

const CONFIG: [string, string, number][] = [
  ['capital', 'Modal awal', 10000], ['lots', 'Lot tetap', 0.1], ['risk_percent', 'Risiko per trade % (perlu SL)', 0],
  ['contract_size', 'Ukuran kontrak', 100], ['spread', 'Spread (harga)', 0], ['slippage', 'Slippage (harga)', 0], ['commission', 'Komisi per lot', 0],
]
const MAX_ROWS = 500

interface Props {
  dataset: Dataset
  timeframe: string
  day: Day
  run: Run | null
  onRun: (run: Run | null) => void
  onJump: (run: Run, time: number) => void
}

export function BacktestPanel({ dataset, timeframe, day, run, onRun, onJump }: Props) {
  const [strategies, setStrategies] = useState<ScriptInfo[]>([])
  const [name, setName] = useState('')
  const [params, setParams] = useState<Record<string, unknown>>({})
  const [config, setConfig] = useState(() => Object.fromEntries(CONFIG.map(([key, , value]) => [key, value])))
  const [start, setStart] = useState('')
  const [end, setEnd] = useState('')
  const [runs, setRuns] = useState<RunSummary[]>([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const fail = (e: unknown) => setError((e as Error).message)
  const choose = (next: string, list = strategies) => { setName(next); setParams({ ...(list.find((s) => s.name === next)?.params ?? {}) }) }

  async function reload() {
    try {
      const [list, history] = await Promise.all([api.scripts('strategies'), api.runs()])
      setStrategies(list); setRuns(history)
      if (!list.some((s) => s.name === name)) choose(list[0]?.name ?? '', list)
    } catch (e) { fail(e) }
  }
  useEffect(() => { void reload() }, [])
  useEffect(() => {
    // default range: the most recent year
    const text = (ms: number) => new Date(ms).toISOString().slice(0, 16)
    setStart(text(Math.max(dataset.start, dataset.end - 365 * 86400_000))); setEnd(text(dataset.end))
    setConfig((c) => ({ ...c, contract_size: dataset.symbol.startsWith('XAU') ? 100 : 100000 }))
  }, [dataset.id])

  async function execute() {
    setBusy(true); setError('')
    try {
      const result = await api.backtest({
        dataset_id: dataset.id, strategy: name, timeframe, params, config, start: parseUtc(start), end: parseUtc(end), ...day,
      })
      onRun(result); setRuns(await api.runs())
    } catch (e) { fail(e) }
    setBusy(false)
  }

  const selected = strategies.find((s) => s.name === name)

  return (
    <section className="panel" aria-label="Backtest">
      <div className="column">
        <h3>Backtest {dataset.symbol} {timeframe}</h3>
        <label>Strategi
          <select value={name} onChange={(e) => choose(e.target.value)}>
            {strategies.map((s) => <option key={s.name} value={s.name}>{s.name}{s.error ? ' (error)' : ''}</option>)}
          </select>
        </label>
        <button onClick={reload}>Muat ulang daftar</button>
        {selected?.error && <p className="error">{selected.error}</p>}
        <label>Dari (UTC)<input type="datetime-local" value={start} onChange={(e) => setStart(e.target.value)} /></label>
        <label>Sampai (UTC)<input type="datetime-local" value={end} onChange={(e) => setEnd(e.target.value)} /></label>
        <details open><summary>Parameter strategi</summary><ParamsForm key={name} values={params} onChange={setParams} /></details>
        <details><summary>Biaya dan ukuran posisi</summary>
          {CONFIG.map(([key, text]) => (
            <label key={key}>{text}<input type="number" step="any" min="0" value={config[key]} onChange={(e) => setConfig({ ...config, [key]: Number(e.target.value) })} /></label>
          ))}
        </details>
        <button className="primary" disabled={busy || !name} onClick={execute}>{busy ? 'Berjalan…' : 'Jalankan backtest'}</button>
        {error && <pre className="error">{error}</pre>}
      </div>

      <div className="column grow">
        {run ? <Result run={run} onJump={onJump} /> : <p>Belum ada hasil.</p>}
      </div>

      <div className="column">
        <h3>Riwayat run</h3>
        <table>
          <thead><tr><th>Strategi</th><th>Net</th><th>PF</th><th>Trade</th><th /></tr></thead>
          <tbody>
            {runs.map((r) => (
              <tr key={r.id} className={run?.id === r.id ? 'active' : ''} title={`${JSON.stringify(r.params)}\n${JSON.stringify(r.config)}`}>
                <td><button onClick={() => api.run(r.id).then(onRun).catch(fail)}>{r.strategy} {r.symbol} {r.timeframe}</button></td>
                <td>{formatNumber(r.metrics.net_profit)}</td><td>{formatNumber(r.metrics.profit_factor)}</td><td>{r.metrics.trades}</td>
                <td><button aria-label="Hapus run" onClick={() => api.deleteRun(r.id).then(() => { if (run?.id === r.id) onRun(null); return reload() }).catch(fail)}>×</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function Result({ run, onJump }: { run: Run; onJump: Props['onJump'] }) {
  const m = run.metrics
  const stats: [string, string][] = [
    ['Net profit', formatNumber(m.net_profit)], ['Trade', String(m.trades)], ['Win rate', m.win_rate === null ? '–' : `${formatNumber(m.win_rate, 1)}%`],
    ['Profit factor', formatNumber(m.profit_factor)], ['Expectancy', formatNumber(m.expectancy)],
    ['Max drawdown', `${formatNumber(m.max_drawdown)} (${formatNumber(m.max_drawdown_percent, 1)}%)`],
  ]
  return (
    <>
      <div className="stats">{stats.map(([label, value]) => <div key={label}><small>{label}</small><b data-testid={label}>{value}</b></div>)}</div>
      <p className="note">{run.strategy} · {run.symbol} {run.timeframe} · {formatTime(run.start)} – {formatTime(run.end)}
        {run.skipped_orders ? ` · ${run.skipped_orders} order dilewati (ukuran posisi tidak bisa dihitung)` : ''}</p>
      {!!run.fixed_lot_orders && <p className="error">{run.fixed_lot_orders} order tanpa SL memakai lot tetap, bukan risiko per trade.</p>}
      <Curve title="Equity" values={run.equity.map((e) => e.equity)} color="#26a69a" />
      <Curve title="Drawdown" values={run.equity.map((e) => -e.drawdown)} color="#ef5350" />
      <table>
        <thead><tr><th>Sisi</th><th>Lot</th><th>Entry (UTC)</th><th>Harga</th><th>Exit</th><th>Harga</th><th>Alasan</th><th>PnL</th></tr></thead>
        <tbody>
          {run.trades.slice(-MAX_ROWS).reverse().map((t, i) => (
            <tr key={i} onClick={() => onJump(run, t.entry_time)} title="Lihat di chart">
              <td>{t.side}</td><td>{t.lots}</td><td>{formatTime(t.entry_time)}</td><td>{t.entry_price.toFixed(5)}</td>
              <td>{formatTime(t.exit_time)}</td><td>{t.exit_price.toFixed(5)}</td><td>{t.reason}</td>
              <td className={t.pnl > 0 ? 'win' : 'loss'}>{formatNumber(t.pnl)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {run.trades.length > MAX_ROWS && <p className="note">Menampilkan {MAX_ROWS} trade terakhir dari {run.trades.length}.</p>}
    </>
  )
}

function Curve({ title, values, color }: { title: string; values: number[]; color: string }) {
  if (!values.length) return null
  const low = values.reduce((a, b) => Math.min(a, b))
  const high = values.reduce((a, b) => Math.max(a, b))
  const points = values.map((v, i) => `${(i / Math.max(1, values.length - 1)) * 1000},${100 - ((v - low) / (high - low || 1)) * 96 - 2}`).join(' ')
  return (
    <figure>
      <figcaption>{title}: {formatNumber(low)} … {formatNumber(high)}</figcaption>
      <svg viewBox="0 0 1000 100" preserveAspectRatio="none" role="img" aria-label={title}>
        <polyline points={points} fill="none" stroke={color} strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
      </svg>
    </figure>
  )
}
