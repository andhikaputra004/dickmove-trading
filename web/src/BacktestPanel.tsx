import { useEffect, useState } from 'react'
import { api, type Dataset, type Day, type Metrics, type MultiTimeframeResult, type Project, type Run, type RunSummary, type ScriptInfo, type SweepResult, type Trade, type WalkForwardRun } from './api'
import { formatNumber, formatPrice, formatTime, parseUtc } from './format'
import { CompareRuns } from './CompareRuns'
import { DecisionsPanel } from './DecisionsPanel'
import { DiagnosisPanel } from './DiagnosisPanel'
import { ExportLinks } from './ExportLinks'
import { MultiTimeframePanel, MultiTimeframeView } from './MultiTimeframe'
import { OrdersPanel } from './OrdersPanel'
import { ParamsForm } from './ParamsForm'
import { TradeTable } from './TradeTable'
import { ValidationPanel } from './ValidationPanel'
import { SweepPanel, SweepView } from './Sweep'
import type { MetricKey } from './sweepStats'
import { isTimeframeCode, sortTimeframes } from './timeframes'
import { SelectionPanel } from './SelectionPanel'
import { WalkForwardPanel, WalkForwardView } from './WalkForward'
import { Button, Callout, CheckBoxItem, Dropdown, Input, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui'

const CONFIG: [string, string, number][] = [
  ['capital', 'Modal awal', 10000], ['lots', 'Lot tetap', 0.1], ['risk_percent', 'Risiko per trade % (perlu SL)', 0],
  ['contract_size', 'Ukuran kontrak', 100], ['spread', 'Spread (harga)', 0], ['slippage', 'Slippage (harga)', 0], ['commission', 'Komisi per lot', 0],
]
/** margin and swap settings; stop-out is typed as a percent and sent as a fraction (50 -> 0.5); swap may be a credit */
const MARGIN: [string, string, number, boolean][] = [
  ['leverage', 'Leverage (0 = tanpa batas)', 30, false], ['stop_out_pct', 'Stop-out % (0 = mati)', 50, false],
  ['swap_long', 'Swap long / lot / malam', 0, true], ['swap_short', 'Swap short / lot / malam', 0, true],
]
const MODES = [{ value: 'explore', label: 'Explore' }, { value: 'strict', label: 'Strict (butuh Study ID)' }, { value: 'locked', label: 'Locked (sekali jalan)' }]
const MIN_COMPARE = 2
const MAX_COMPARE = 4
const LOG_ROWS = 10
const SPLIT = 0.7
const PARTS = { train: 'Latih', test: 'Uji' } as const
const percent = (value: number | null | undefined, digits = 2) => (value == null ? '–' : `${formatNumber(value, digits)}%`)

/** The figures of one run, in report order. */
function figures(m: Metrics): [string, string][] {
  return [
    ['Total return', percent(m.total_return_percent)], ['CAGR', percent(m.cagr)],
    ['Max drawdown', `${formatNumber(m.max_drawdown)} (${formatNumber(m.max_drawdown_percent, 1)}%)`],
    ['Return / Max DD', formatNumber(m.return_to_drawdown ?? null)], ['Win rate', percent(m.win_rate, 1)],
    ['Profit factor', formatNumber(m.profit_factor)], ['Trade', String(m.trades)],
    ['Net profit', formatNumber(m.net_profit)], ['Expectancy', formatNumber(m.expectancy)],
    ['Sharpe (MTM)', formatNumber(m.sharpe ?? null)], ['Sortino', formatNumber(m.sortino ?? null)],
    ['VaR / CVaR 95%', m.var_95 == null ? '–' : `${percent(m.var_95 * 100)} / ${percent((m.cvar_95 ?? 0) * 100)}`],
  ]
}

interface Props {
  dataset: Dataset
  timeframe: string
  day: Day
  run: Run | null
  onRun: (run: Run | null) => void
  onJump: (run: Run, time: number) => void
  onSimulate: (run: Run, from?: number) => void
  projectsEnabled?: boolean
  projects?: Project[]
  activeProjectId?: string
  onProjectsChanged?: () => void
}

export const canLogDecisions = (form: { strategy: string; mode: string; split: boolean; study: string }) =>
  form.strategy === 'mtf_trend_pullback' && form.mode === 'explore' && !form.split && !form.study.trim()

/** Runs made before the diagnosis capture existed lack ids, initial risk and MFE/MAE: say so next to the result. */
export const captureBadge = (run: Run) => (run.capture?.legacy ? 'Data capture tidak lengkap (run lama): Diagnosis perlu run ulang' : null)

export const engineBadge = (run: Run) => (run.engine_version ? `ENGINE v${run.engine_version}` : 'ENGINE lama')

/** Short HTF label for a strategy using ctx.tf(...), reflecting live parameter overrides when present. */
export function strategyHtfBadge(script: ScriptInfo | undefined, params: Record<string, unknown> = {}): string | null {
  if (!script?.uses_mtf) return null
  const active: string[] = []
  const paramKeys = script.mtf_params ?? []
  for (const key of paramKeys) {
    const value = params[key]
    if (isTimeframeCode(value)) active.push(value)
  }
  const combined = sortTimeframes(active.length ? active : (script.higher_timeframes ?? []))
  return combined.length ? `MTF · HTF: ${combined.join(', ')}` : 'MTF · ctx.tf'
}

/** Short HTF label for a stored backtest run that accessed ctx.tf(...). */
export function runHtfBadge(run: Pick<RunSummary, 'higher_timeframes'>): string | null {
  return run.higher_timeframes?.length ? `HTF: ${run.higher_timeframes.join(', ')}` : null
}

export function BacktestPanel({
  dataset, timeframe, day, run, onRun, onJump, onSimulate,
  projectsEnabled = false, projects = [], activeProjectId = '', onProjectsChanged,
}: Props) {
  const [strategies, setStrategies] = useState<ScriptInfo[]>([])
  const [name, setName] = useState('')
  const [params, setParams] = useState<Record<string, unknown>>({})
  const [config, setConfig] = useState(() => Object.fromEntries(CONFIG.map(([key, , value]) => [key, value])))
  const [start, setStart] = useState('')
  const [end, setEnd] = useState('')
  const [runs, setRuns] = useState<RunSummary[]>([])
  const [runFilter, setRunFilter] = useState('all')
  const [autoAttach, setAutoAttach] = useState(true)
  const [activeProjectRunIds, setActiveProjectRunIds] = useState<string[]>([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  /** run the first 70% (train) and the last 30% (test) of the range separately */
  const [split, setSplit] = useState(false)
  const [pair, setPair] = useState<Run[] | null>(null)
  const [margin, setMargin] = useState(() => Object.fromEntries(MARGIN.map(([key, , value]) => [key, value])))
  const [mode, setMode] = useState('explore')
  const [study, setStudy] = useState('')
  const [chosen, setChosen] = useState<string[]>([])
  const [comparing, setComparing] = useState(false)
  const [wf, setWf] = useState<WalkForwardRun | null>(null)
  const [sw, setSw] = useState<SweepResult | null>(null)
  const [mtf, setMtf] = useState<MultiTimeframeResult | null>(null)
  const [metric, setMetric] = useState<MetricKey>('sharpe')
  const [logDecisions, setLogDecisions] = useState(false)

  const fail = (e: unknown) => setError((e as Error).message)
  const choose = (next: string, list = strategies) => { setName(next); setParams({ ...(list.find((s) => s.name === next)?.params ?? {}) }) }
  const activeProject = projects.find((p) => p.id === activeProjectId) ?? null
  const attachProjectId = projectsEnabled && autoAttach && activeProjectId ? activeProjectId : undefined

  async function loadRuns(filter = runFilter) {
    const query = !projectsEnabled || filter === 'all' ? undefined
      : filter === 'unassigned' ? { unassigned: true }
        : filter === 'active' ? (activeProjectId ? { project_id: activeProjectId } : undefined)
          : { project_id: filter }
    const [history, activeRuns] = await Promise.all([
      api.runs(query),
      projectsEnabled && activeProjectId ? api.runs({ project_id: activeProjectId }) : Promise.resolve<RunSummary[]>([]),
    ])
    setRuns(history)
    setActiveProjectRunIds(activeRuns.map((r) => r.id))
  }

  async function reload() {
    try {
      const [list] = await Promise.all([api.scripts('strategies'), loadRuns()])
      setStrategies(list)
      if (!list.some((s) => s.name === name)) choose(list[0]?.name ?? '', list)
    } catch (e) { fail(e) }
  }
  useEffect(() => { void reload() }, [])
  useEffect(() => { void loadRuns().catch(fail) }, [runFilter, activeProjectId, projectsEnabled])
  useEffect(() => {
    // default range: the most recent year
    const text = (ms: number) => new Date(ms).toISOString().slice(0, 16)
    setStart(text(Math.max(dataset.start, dataset.end - 365 * 86400_000))); setEnd(text(dataset.end))
    setConfig((c) => ({ ...c, contract_size: dataset.symbol.startsWith('XAU') ? 100 : 100000 }))
  }, [dataset.id])

  async function execute() {
    setBusy(true); setError('')
    try {
      const { stop_out_pct, ...margins } = margin
      const body = {
        dataset_id: dataset.id, strategy: name, timeframe, params, start: parseUtc(start), end: parseUtc(end), ...day,
        config: { ...config, ...margins, stop_out_level: stop_out_pct / 100 }, research_mode: mode,
        ...(study.trim() ? { study_id: study.trim() } : {}),
        ...(attachProjectId ? { project_id: attachProjectId } : {}),
      }
      if (split) {
        const train = await api.backtest({ ...body, part: 'train', split: SPLIT })
        const test = await api.backtest({ ...body, part: 'test', split: SPLIT })
        setPair([train, test]); onRun(train)
      } else {
        const logged = logDecisions && canLogDecisions({ strategy: name, mode, split, study })
        setPair(null); onRun(await api.backtest(logged ? { ...body, decision_log: true } : body))
      }
      await loadRuns()
      if (attachProjectId) onProjectsChanged?.()
    } catch (e) { fail(e) }
    setBusy(false)
  }

  const selected = strategies.find((s) => s.name === name)
  const selectedHtf = strategyHtfBadge(selected, params)
  const effectiveConfig = { ...config, ...Object.fromEntries(Object.entries(margin).filter(([k]) => k !== 'stop_out_pct')), stop_out_level: margin.stop_out_pct / 100 }

  return (
    <section className="panel" aria-label="Backtest">
      <div className="column">
        <h3>Backtest {dataset.symbol} {timeframe}</h3>
        <span>Strategi
          <Dropdown label="Strategi" value={name} options={strategies.map((s) => ({ value: s.name, label: `${s.name}${s.error ? ' (error)' : ''}` }))} onChange={choose} />
        </span>
        {selectedHtf && <p className="mtf-info"><b className="badge" data-testid="strategy-htf-badge">{selectedHtf}</b></p>}
        <Button size="small" variant="secondary" onClick={reload}>Muat ulang daftar</Button>
        {selected?.error && <Callout variant="danger" description={selected.error} />}
        <label>Dari (UTC)<Input size="small" type="datetime-local" value={start} onChange={(e) => setStart(e.target.value)} /></label>
        <label>Sampai (UTC)<Input size="small" type="datetime-local" value={end} onChange={(e) => setEnd(e.target.value)} /></label>
        <Button size="small" variant="secondary" onClick={() => { setStart(''); setEnd('') }} title="Kosong = dari data pertama sampai terakhir">Semua data</Button>
        <details open><summary>Parameter strategi</summary><ParamsForm key={name} values={params} onChange={setParams} /></details>
        <details><summary>Biaya dan ukuran posisi</summary>
          {CONFIG.map(([key, text]) => (
            <label key={key}>{text}<Input size="small" type="number" step="any" min="0" value={config[key]} onChange={(e) => setConfig({ ...config, [key]: Number(e.target.value) })} /></label>
          ))}
        </details>
        <details><summary>Margin, stop-out dan swap</summary>
          {MARGIN.map(([key, text, , signed]) => (
            <label key={key}>{text}<Input size="small" type="number" step="any" min={signed ? undefined : '0'} value={margin[key]} onChange={(e) => setMargin({ ...margin, [key]: Number(e.target.value) })} /></label>
          ))}
        </details>
        <details><summary>Mode riset</summary>
          <span>Mode<Dropdown label="Mode riset" value={mode} options={MODES} onChange={setMode} /></span>
          <label>Study ID<Input size="small" aria-label="Study ID" placeholder="mis. ma-cross-2024" value={study} onChange={(e) => setStudy(e.target.value)} /></label>
          <small className="note">Study ID menghitung jumlah percobaan untuk DSR.</small>
        </details>
        <WalkForwardPanel dataset={dataset} timeframe={timeframe} day={day} strategy={name} params={params} start={start} end={end} run={wf}
          config={effectiveConfig} projectId={attachProjectId}
          onRun={(r) => { setWf(r); void loadRuns(); if (attachProjectId) onProjectsChanged?.() }} />
        <SelectionPanel dataset={dataset} timeframe={timeframe} day={day} strategy={name} params={params} config={effectiveConfig} projectId={attachProjectId} />
        <SweepPanel dataset={dataset} timeframe={timeframe} day={day} strategy={name} declared={selected?.params ?? {}} params={params} start={start} end={end} mode={mode} study={study}
          config={effectiveConfig} projectId={attachProjectId}
          onRun={(r) => { setSw(r); void loadRuns(); if (attachProjectId) onProjectsChanged?.() }} />
        <MultiTimeframePanel dataset={dataset} day={day} strategy={name} params={params} start={start} end={end} mode={mode} study={study} result={mtf}
          config={effectiveConfig} projectId={attachProjectId}
          onRun={(r) => { setMtf(r); void loadRuns(); if (attachProjectId) onProjectsChanged?.() }} />
        {projectsEnabled && activeProject && (
          <CheckBoxItem label={`Pasang otomatis ke proyek: ${activeProject.name}`} checked={autoAttach} onChange={setAutoAttach} />
        )}
        <CheckBoxItem label={`Latih/uji ${SPLIT * 100}/${Math.round((1 - SPLIT) * 100)}`} checked={split} onChange={setSplit} />
        {canLogDecisions({ strategy: name, mode, split, study }) && <CheckBoxItem label="Catat keputusan" checked={logDecisions} onChange={setLogDecisions} />}
        <Button variant="primary" disabled={busy || !name || (mode === 'strict' && !study.trim())} onClick={execute}>{busy ? 'Berjalan…' : 'Jalankan backtest'}</Button>
        {error && <Callout variant="danger" description={error} />}
      </div>

      <div className="column grow">
        {comparing && chosen.length >= MIN_COMPARE && <CompareRuns ids={chosen} onClose={() => setComparing(false)} />}
        {pair && run && pair.some((r) => r.id === run.id) && <Compare runs={pair} current={run} onRun={onRun} />}
        {mtf && <MultiTimeframeView result={mtf} onOpen={(id) => api.run(id).then(onRun).catch(fail)} onCompare={(ids) => { setChosen(ids); setComparing(true) }} />}
        {sw && <SweepView result={sw} metric={metric} onMetric={setMetric} onOpen={(id) => api.run(id).then(onRun).catch(fail)} />}
        {wf && <WalkForwardView run={wf} />}
        {run ? <Result run={run} onJump={onJump} onSimulate={onSimulate} /> : <p>Belum ada hasil.</p>}
      </div>

      <div className="column">
        <h3>Riwayat run</h3>
        {projectsEnabled && (
          <Dropdown
            label="Filter proyek riwayat run"
            value={runFilter}
            options={[
              { value: 'all', label: 'Semua run' },
              ...(activeProject ? [{ value: 'active', label: `Proyek aktif: ${activeProject.name}` }] : []),
              { value: 'unassigned', label: 'Tanpa proyek (Inbox)' },
              ...projects.filter((p) => p.id !== activeProjectId).map((p) => ({ value: p.id, label: `Proyek: ${p.name}` })),
            ]}
            onChange={setRunFilter}
          />
        )}
        <Button size="small" variant="secondary" disabled={chosen.length < MIN_COMPARE} onClick={() => setComparing(true)}
          title={`Pilih ${MIN_COMPARE}–${MAX_COMPARE} run dengan kotak centang`}>Bandingkan ({chosen.length})</Button>
        <Table>
          <TableHeader><TableRow><TableHead /><TableHead>Strategi</TableHead><TableHead>Net</TableHead><TableHead>PF</TableHead><TableHead>Trade</TableHead>{projectsEnabled && activeProject && <TableHead>Proyek</TableHead>}<TableHead /></TableRow></TableHeader>
          <TableBody>
            {runs.map((r) => {
              const inActive = activeProjectRunIds.includes(r.id)
              return (
              <TableRow key={r.id} data-run={r.id} className={run?.id === r.id ? 'active' : ''} title={`${JSON.stringify(r.params)}\n${JSON.stringify(r.config)}`}>
                <TableCell><CheckBoxItem label={<span className="sr-only">Pilih {r.strategy} {r.symbol}</span>} checked={chosen.includes(r.id)} disabled={!chosen.includes(r.id) && chosen.length >= MAX_COMPARE}
                  onChange={(on) => setChosen(on ? [...chosen, r.id] : chosen.filter((id) => id !== r.id))} /></TableCell>
                <TableCell><Button size="extra-small" variant="tertiary" onClick={() => (r.kind === 'walk-forward' ? api.run(r.id).then((x) => setWf(x as unknown as WalkForwardRun)) : api.run(r.id).then(onRun)).catch(fail)}>{r.kind === 'walk-forward' ? 'WF · ' : ''}{r.strategy} {r.symbol} {r.timeframe}{r.higher_timeframes?.length ? ` · HTF ${r.higher_timeframes.join(',')}` : ''}{r.part ? ` · ${PARTS[r.part]}` : ''}</Button></TableCell>
                <TableCell>{formatNumber(r.metrics.net_profit)}</TableCell><TableCell>{formatNumber(r.metrics.profit_factor)}</TableCell><TableCell>{r.metrics.trades}</TableCell>
                {projectsEnabled && activeProject && (
                  <TableCell>
                    <Button size="extra-small" variant="tertiary" onClick={() => (
                      inActive
                        ? api.detachProjectItem(activeProject.id, 'run', r.id)
                        : api.attachProjectItem(activeProject.id, 'run', r.id)
                    ).then(() => { onProjectsChanged?.(); return loadRuns() }).catch(fail)}>
                      {inActive ? 'Lepas' : '+ Pasang'}
                    </Button>
                  </TableCell>
                )}
                <TableCell><Button size="extra-small" variant="tertiary" aria-label="Hapus run" onClick={() => api.deleteRun(r.id).then(() => { if (run?.id === r.id) onRun(null); setChosen((c) => c.filter((id) => id !== r.id)); onProjectsChanged?.(); return reload() }).catch(fail)}>×</Button></TableCell>
              </TableRow>
              )
            })}
          </TableBody>
        </Table>
      </div>
    </section>
  )
}

function Result({ run, onJump, onSimulate }: { run: Run } & Pick<Props, 'onJump' | 'onSimulate'>) {
  const stats = figures(run.metrics)
  const [tab, setTab] = useState<'hasil' | 'diagnosis'>('hasil')
  return (
    <>
      <div role="tablist" aria-label="Hasil backtest" className="exports">
        <Button role="tab" aria-selected={tab === 'hasil'} size="extra-small" variant={tab === 'hasil' ? 'primary' : 'secondary'} onClick={() => setTab('hasil')}>Hasil</Button>
        <Button role="tab" aria-selected={tab === 'diagnosis'} size="extra-small" variant={tab === 'diagnosis' ? 'primary' : 'secondary'} onClick={() => setTab('diagnosis')}>Diagnosis</Button>
      </div>
      {tab === 'diagnosis' ? <>
        {run.decision_log && <DecisionsPanel key={`keputusan-${run.id}`} runId={run.id} onReplay={(observed) => onSimulate(run, observed)} />}
        <DiagnosisPanel key={run.id} runId={run.id} trades={run.trades} onJump={(time) => onJump(run, time)} />
      </> : <>
      <Button variant="primary" onClick={() => onSimulate(run)} title="Putar run ini di chart, candle demi candle">Putar simulasi</Button>
      <ExportLinks runId={run.id} />
      <p><b className="badge" data-testid="engine-badge">{engineBadge(run)}</b>
        {captureBadge(run) && <b className="badge loss" data-testid="capture-badge">{captureBadge(run)}</b>}
        {runHtfBadge(run) && <b className="badge" data-testid="run-htf-badge">{runHtfBadge(run)}</b>}
        {!!run.stop_outs?.length && <b className="badge loss" data-testid="stop-outs">{run.stop_outs.length} stop-out</b>}
        {run.snapshot?.research_mode && run.snapshot.research_mode !== 'explore' && <b className="badge">{run.snapshot.research_mode}{run.snapshot.study_id ? ` · ${run.snapshot.study_id}` : ''}</b>}</p>
      <div className="stats">{stats.map(([label, value]) => <div key={label}><small>{label}</small><b data-testid={label}>{value}</b></div>)}</div>
      <p className="note">{run.strategy} · {run.symbol} {run.timeframe}{run.part ? ` · data ${PARTS[run.part].toLowerCase()}` : ''} · {formatTime(run.start)} – {formatTime(run.end)}
        {run.skipped_orders ? ` · ${run.skipped_orders} order dilewati (ukuran posisi tidak bisa dihitung)` : ''}</p>
      {!!run.fixed_lot_orders && <Callout variant="warning" description={`${run.fixed_lot_orders} order tanpa SL memakai lot tetap, bukan risiko per trade.`} />}
      {run.warnings?.map((text) => <Callout key={text} variant="warning" description={text} />)}
      <Curve title="Equity" values={run.equity.map((e) => e.equity)} color="var(--openui-text-success-primary)" />
      <Curve title="Drawdown" values={run.equity.map((e) => -e.drawdown)} color="var(--openui-text-danger-primary)" />
      <OrdersPanel orders={run.orders} />
      <ValidationPanel key={run.id} run={run} />
      {!!run.metrics.yearly?.length && (
        <details><summary>Return per tahun</summary>
          <Table aria-label="Return per tahun"><TableBody>
            {run.metrics.yearly.map((y) => <TableRow key={y.year}><TableCell>{y.year}</TableCell><TableCell className={(y.return_percent ?? 0) >= 0 ? 'win' : 'loss'}>{percent(y.return_percent)}</TableCell></TableRow>)}
          </TableBody></Table>
        </details>
      )}
      <details open><summary>Log {LOG_ROWS} trade pertama</summary><FirstTrades run={run} onJump={onJump} /></details>
      <h4>Semua trade (terbaru dulu)</h4>
      <TradeTable trades={run.trades} onJump={(time) => onJump(run, time)} />
      </>}
    </>
  )
}

/** The first trades with everything needed to check entries and stop moves by hand. */
function FirstTrades({ run, onJump }: { run: Run; onJump: Props['onJump'] }) {
  const oneR = (t: Trade) => (t.initial_sl == null ? null : Math.abs(t.entry_price - t.initial_sl))
  return (
    <Table aria-label="Log trade pertama">
      <TableHeader><TableRow><TableHead>#</TableHead><TableHead>Sisi</TableHead><TableHead>Entry (UTC)</TableHead><TableHead>Harga</TableHead><TableHead>SL awal</TableHead><TableHead>1R</TableHead><TableHead>SL digeser</TableHead><TableHead>Exit</TableHead><TableHead>Harga</TableHead><TableHead>Alasan</TableHead><TableHead>R</TableHead><TableHead>PnL</TableHead></TableRow></TableHeader>
      <TableBody>
        {run.trades.slice(0, LOG_ROWS).map((t, i) => (
          <TableRow key={i} onClick={() => onJump(run, t.entry_time)} title="Lihat di chart">
            <TableCell>{i + 1}</TableCell><TableCell>{t.side}</TableCell><TableCell>{formatTime(t.entry_time)}</TableCell><TableCell>{formatPrice(t.entry_price)}</TableCell>
            <TableCell>{formatPrice(t.initial_sl ?? t.sl)}</TableCell><TableCell>{formatPrice(oneR(t))}</TableCell>
            <TableCell className="moves">{t.stops?.length ? t.stops.map(([time, value]) => `${formatTime(time).slice(5)} → ${formatPrice(value)}`).join(', ') : '–'}</TableCell>
            <TableCell>{formatTime(t.exit_time)}</TableCell><TableCell>{formatPrice(t.exit_price)}</TableCell><TableCell>{t.reason}</TableCell>
            <TableCell>{t.r_multiple == null ? '–' : formatNumber(t.r_multiple)}</TableCell>
            <TableCell className={t.pnl > 0 ? 'win' : 'loss'}>{formatNumber(t.pnl)}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}

/** Train and test side by side: an edge that holds only on the train part is likely overfit. */
function Compare({ runs, current, onRun }: { runs: Run[]; current: Run; onRun: Props['onRun'] }) {
  const rows = runs.map((r) => figures(r.metrics))
  const years = [...new Set(runs.flatMap((r) => r.metrics.yearly?.map((y) => y.year) ?? []))].sort()
  const yearOf = (r: Run, year: number) => r.metrics.yearly?.find((y) => y.year === year)?.return_percent
  return (
    <Table className="compare" aria-label="Latih vs uji">
      <TableHeader><TableRow><TableHead />{runs.map((r) => (
        <TableHead key={r.id}><Button size="extra-small" variant={r.id === current.id ? 'primary' : 'secondary'} onClick={() => onRun(r)}>{r.part ? PARTS[r.part] : r.id}</Button>
          <small> {formatTime(r.start).slice(0, 10)} – {formatTime(r.end).slice(0, 10)}</small></TableHead>
      ))}</TableRow></TableHeader>
      <TableBody>
        {rows[0].map(([label], i) => <TableRow key={label}><TableCell>{label}</TableCell>{rows.map((row, j) => <TableCell key={j} data-testid={`${runs[j].part}-${label}`}>{row[i][1]}</TableCell>)}</TableRow>)}
        {years.map((year) => <TableRow key={year}><TableCell>Return {year}</TableCell>{runs.map((r) => <TableCell key={r.id}>{percent(yearOf(r, year))}</TableCell>)}</TableRow>)}
      </TableBody>
    </Table>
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
