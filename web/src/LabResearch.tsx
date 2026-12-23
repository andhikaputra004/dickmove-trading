import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { api, type LabPopulation, type LabProtocol } from './api'
import { formatNumber, formatTime } from './format'
import { JobProgress } from './JobProgress'
import { useJob } from './jobs'
import { Population } from './LabCharts'
import { Button, Callout, CheckBoxItem, Dropdown, Input, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui'

export const VIEWS = [
  ['experiment', 'Eksperimen'], ['factors', 'Faktor'], ['robustness', 'Ketahanan'],
  ['portfolio', 'Portofolio'], ['queue', 'Antrean'], ['assistant', 'Asisten'],
] as const
export type LabViewName = (typeof VIEWS)[number][0]

const n = (v: number | null | undefined, digits = 2) => (v == null ? '–' : formatNumber(v, digits))
const range = (v: number[] | null | undefined, digits = 2) => (v ? `${n(v[0], digits)} … ${n(v[1], digits)}` : '–')
const ARM: Record<string, string> = { control: 'Kontrol', bos: 'BOS' }
const frozenOnly = (protocols: LabProtocol[]) => protocols.filter((p) => p.status !== 'draft')
const label = (p: LabProtocol) => `${p.draft.name} · ${p.frozen?.plan.symbol ?? ''} · tunggu ${p.draft.rule.wait_bars ?? 8} · ${p.id.slice(0, 4)}`

function Grid({ name, head, rows }: { name: string; head: string[]; rows: ReactNode[][] }) {
  return (
    <Table aria-label={name}>
      <TableHeader><TableRow>{head.map((h) => <TableHead key={h}>{h}</TableHead>)}</TableRow></TableHeader>
      <TableBody>{rows.map((row, i) => <TableRow key={i}>{row.map((cell, j) => <TableCell key={j}>{cell}</TableCell>)}</TableRow>)}</TableBody>
    </Table>
  )
}

function Warnings({ items }: { items: string[] }) {
  return <>{items.map((w) => <Callout key={w} variant="warning" description={w} />)}</>
}

/** One request at a time; an answer that arrives after the choice changed is dropped. */
function useAsk() {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const scope = useRef(0)
  const reset = useCallback(() => { scope.current++; setError('') }, [])
  const ask = useCallback(async (action: (shown: () => boolean) => Promise<void>) => {
    const asked = ++scope.current
    const shown = () => scope.current === asked
    setBusy(true); setError('')
    try { await action(shown) } catch (e) { if (shown()) setError(e instanceof Error ? e.message : String(e)) }
    setBusy(false)
  }, [])
  return { busy, error, ask, reset }
}

/** Studies run as background jobs; the job only names the study, the numbers are read again through the seals. */
function useStudy<T>() {
  const { job, run, cancel } = useJob()
  const { busy, error, ask, reset } = useAsk()
  const [data, setData] = useState<{ result: T } | null>(null)
  const compute = (study: string, body: object) => ask(async (shown) => {
    setData(null)
    const done = await run<{ study_id: string }>('lab-study', { study, body: { ...body, idempotency_key: crypto.randomUUID() } })
    if (!done) return
    const found = await api.labStudy<{ result: T }>(done.study_id)
    if (shown()) setData(found)
  })
  const clear = () => { reset(); setData(null) }
  const status = (
    <>
      {error && <Callout variant="danger" description={error} />}
      {busy && job && <JobProgress job={job} label="Studi" onCancel={cancel} />}
    </>
  )
  return { busy, result: data?.result ?? null, compute, clear, status }
}

interface Cell {
  n: number; missing: number; median: number | null; median_ci: number[] | null; pooled: number | null
  non_overlapping?: { n: number; pooled: number | null }
  folds: { fold: number; n: number; ties: number; missing: number; ic: number | null; ic_controlled: number | null }[]
  buckets: { fold: number; held: string | null; edges: number[]; cells: { bucket: number; n: number; mean_bp: number | null; decisions: number[] }[] }[]
}
interface FactorResult {
  disabled: string | null; horizons: number[]; features: string[]; ic: Record<string, Record<string, Cell>>
  dropped_by_reason: Record<string, number>; coverage: { accepted: number; swept: number; latency_sensitive: number; overlapping_labels: Record<string, number> }; not_estimable: Record<string, string>; warnings: string[]
  landmark: { bar: number; horizon: number; difference_bp: number | null; groups: Record<string, { n: number; mean_bp: number | null }>; note: string }
  rows: { decision_at: number; fold: number; source: string; sweep_depth: number | null; atr_relative: number | null }[]
}
const FEATURE: Record<string, string> = { sweep_depth: 'Kedalaman sweep / ATR', atr_relative: 'Volatilitas (ATR / harga)' }

function Factors({ protocols }: { protocols: LabProtocol[] }) {
  const [chosen, setChosen] = useState('')
  const [axis, setAxis] = useState('time_series')
  const [horizon, setHorizon] = useState('8')
  const [cell, setCell] = useState<{ feature: string; fold: number; bucket: number } | null>(null)
  const study = useStudy<FactorResult>()
  const protocol = chosen || protocols[0]?.id || ''
  const result = study.result
  const picked = cell && result?.ic[cell.feature]?.[horizon]?.buckets.find((b) => b.fold === cell.fold)?.cells[cell.bucket]
  return (
    <section aria-label="Faktor">
      <p className="note">Apakah sweep lebih dalam mengurutkan hasil bersih masuk langsung? Diagnosis sekunder, bukan syarat promosi.</p>
      <Dropdown label="Protokol faktor" value={protocol} placeholder="(belum ada protokol beku)" options={protocols.map((p) => ({ value: p.id, label: label(p) }))} onChange={(v) => { setChosen(v); study.clear() }} />
      <Dropdown label="Sumbu" value={axis} options={[{ value: 'time_series', label: 'Time series per simbol' }, { value: 'cross_section', label: 'Cross section' }]} onChange={(v) => { setAxis(v); study.clear() }} />
      <Dropdown label="Horizon" value={horizon} options={[4, 8, 24].map((h) => ({ value: String(h), label: `${h} bar M15` }))} onChange={(v) => { setHorizon(v); setCell(null) }} />
      <Button size="small" variant="primary" disabled={study.busy || !protocol} onClick={() => { setCell(null); void study.compute('factors', { protocol_id: protocol, axis }) }}>Hitung faktor</Button>
      {study.status}
      {result?.disabled && <Callout variant="info" description={result.disabled} />}
      {result && !result.disabled && (
        <div data-testid="factor-result">
          <Warnings items={result.warnings} />
          <Grid name="Rank IC" head={['Faktor', 'n', 'Median IC', 'CI 95% median (deskriptif)', 'IC per fold', 'IC terkontrol per fold', 'Hilang']}
            rows={result.features.map((f) => {
              const c = result.ic[f][horizon]
              return [FEATURE[f] ?? f, c.n, n(c.median, 3), range(c.median_ci, 3), c.folds.map((x) => `F${x.fold}: ${n(x.ic, 2)} (n ${x.n}, ties ${x.ties})`).join(' · '), c.folds.map((x) => `F${x.fold}: ${n(x.ic_controlled, 2)}`).join(' · '), c.missing]
            })} />
          <Grid name="Bucket" head={['Faktor', 'Fold', 'Bucket train (bp bersih uji)']}
            rows={result.features.flatMap((f) => result.ic[f][horizon].buckets.map((b) => [FEATURE[f] ?? f, b.fold, b.held ? `ditahan: ${b.held}` : (
              <>{b.cells.map((x) => <Button key={x.bucket} size="extra-small" variant="tertiary" data-testid="bucket" onClick={() => setCell({ feature: f, fold: b.fold, bucket: x.bucket })}>B{x.bucket + 1}: {n(x.mean_bp, 1)} (n {x.n})</Button>)}</>
            )]))} />
          {picked && (
            <ul data-testid="bucket-rows">{picked.decisions.map((t) => {
              const row = result.rows.find((r) => r.decision_at === t)
              return <li key={t}>{formatTime(t)} · kedalaman {n(row?.sweep_depth)} · sumber {row?.source}</li>
            })}</ul>
          )}
          <p className="note">BOS pada landmark bar {result.landmark.bar} (horizon {result.landmark.horizon}): selisih {n(result.landmark.difference_bp, 2)} bp · {Object.entries(result.landmark.groups).map(([k, g]) => `${k} n ${g.n}`).join(' · ')}. {result.landmark.note}</p>
          <p className="note">Peluang diterima {result.coverage.accepted} dari {result.coverage.swept} · label tumpang tindih (horizon {horizon}) {result.coverage.overlapping_labels[horizon]} · IC gabungan tanpa tumpang tindih: {result.features.map((f) => `${FEATURE[f] ?? f} ${n(result.ic[f][horizon].non_overlapping?.pooled, 3)} (n ${result.ic[f][horizon].non_overlapping?.n}) vs semua ${n(result.ic[f][horizon].pooled, 3)} (n ${result.ic[f][horizon].n})`).join('; ')} · sensitif latensi {result.coverage.latency_sensitive}</p>
          <p className="note" data-testid="dropped">Dibuang: {Object.entries(result.dropped_by_reason).map(([k, v]) => `${k} ${v}`).join(' · ') || 'tidak ada'}</p>
          <p className="note">{Object.entries(result.not_estimable).map(([k, v]) => `${k}: ${v}`).join(' ')}</p>
        </div>
      )}
    </section>
  )
}

interface Resampled {
  delta_bp: { estimate: number; ci: number[]; population?: LabPopulation }; p: number; p_adj: number
  folds: { fold: number; days: number; arms: Record<string, { drawdown_percent: { q50: number; q95: number }; over_limit: { probability: number; ci: number[]; mcse: number }; underwater_days: { q50: number; q95: number } }> }[]
}
interface RobustResult {
  lengths: Record<string, Record<string, Resampled>>; primary_length: number; replicates: number; seed: number; warnings: string[]
  state_label: string; fan: { horizon_days: number; points: { day: number; q: number[] }[]; observed: number[] }
  diagnostics: { iid: { ci: number[] }; moving_block: { ci: number[] } }; seed_check: { seed: number; ci: number[] }
  regimes: { rule: string; note: string; folds: { fold: number; threshold: number | null; transitions: number; states: Record<string, { days: number; share: number; episodes: number; mean_delta_bp: number | null; opportunities: number }> }[] }
}

/** Quantiles 2.5/25/50/75/97.5 of the running paired difference, and the observed path. */
function FanChart({ fan }: { fan: RobustResult['fan'] }) {
  const count = fan.points.length
  if (count < 2) return null
  const values = [...fan.points.flatMap((p) => [p.q[0], p.q[4]]), ...fan.observed, 0]
  const low = Math.min(...values), high = Math.max(...values), span = high - low || 1
  const x = (i: number) => 56 + (i / (count - 1)) * 576
  const y = (v: number) => 8 + ((high - v) / span) * 104
  const band = (a: number, b: number) => [...fan.points.map((p, i) => `${x(i)},${y(p.q[a])}`), ...[...fan.points].reverse().map((p, i) => `${x(count - 1 - i)},${y(p.q[b])}`)].join(' ')
  return (
    <figure className="lab-figure">
      <figcaption>Fan chart selisih kumulatif BOS − kontrol (bp), horizon {fan.horizon_days} hari: pita 95% dan 50%, garis = teramati</figcaption>
      <svg viewBox="0 0 640 128" role="img" aria-label="Fan chart" data-testid="fan-chart">
        <polygon className="band" points={band(0, 4)} />
        <polygon className="band" points={band(1, 3)} />
        <line className="axis" x1="56" x2="632" y1={y(0)} y2={y(0)} />
        <polyline className="series" points={fan.observed.map((v, i) => `${x(i)},${y(v)}`).join(' ')} />
        {[high, 0, low].filter((v, i, all) => all.indexOf(v) === i).map((v) => <text key={v} x="50" y={y(v) + 3} textAnchor="end">{n(v, 0)}</text>)}
      </svg>
    </figure>
  )
}

function Robustness({ protocols }: { protocols: LabProtocol[] }) {
  const attempts = protocols.flatMap((p) => p.attempts.filter((a) => a.status === 'succeeded').map((a) => ({ id: a.id, label: `${label(p)} · #${a.attempt_no}` })))
  const [chosen, setChosen] = useState('')
  const study = useStudy<RobustResult>()
  const attempt = chosen || attempts[attempts.length - 1]?.id || ''
  const result = study.result
  const primary = result?.lengths[String(result.primary_length)].base
  return (
    <section aria-label="Ketahanan">
      <p className="note">Selisih berpasangan diacak per blok hari (indeks sama untuk semua lengan dan biaya), lalu lintasan drawdown.</p>
      <Dropdown label="Percobaan ketahanan" value={attempt} placeholder="(belum ada percobaan berhasil)" options={attempts.map((a) => ({ value: a.id, label: a.label }))} onChange={(v) => { setChosen(v); study.clear() }} />
      <Button size="small" variant="primary" disabled={study.busy || !attempt} onClick={() => void study.compute('robustness', { attempt_id: attempt })}>Uji ketahanan</Button>
      {study.status}
      {result && primary && (
        <div data-testid="robust-result">
          <Warnings items={result.warnings} />
          <p><span data-testid="state-badge" className="badge">{result.state_label}</span> R {result.replicates} · seed {result.seed} · seed {result.seed_check.seed}: CI deskriptif {range(result.seed_check.ci)} · IID (diagnosis) {range(result.diagnostics.iid.ci)} · moving block {range(result.diagnostics.moving_block.ci)}</p>
          <Population of={primary.delta_bp.population} />
          <Grid name="Sensitivitas" head={['L (sesi)', 'Biaya', 'Δ bp/hari', 'CI 95% (deskriptif)', 'p (deskriptif)', 'p Holm (deskriptif)']}
            rows={Object.entries(result.lengths).flatMap(([length, cases]) => Object.entries(cases).map(([c, r]) => [length, c, n(r.delta_bp.estimate), range(r.delta_bp.ci), n(r.p, 4), n(r.p_adj, 4)]))} />
          <FanChart fan={result.fan} />
          <Grid name="Drawdown" head={['Fold', 'Hari', 'Lengan', 'MDD median %', 'MDD 95% %', 'P(lewat batas)', 'MCSE', 'Di bawah puncak (hari, 95%)']}
            rows={primary.folds.flatMap((f) => Object.entries(f.arms).map(([arm, a]) => [f.fold, f.days, ARM[arm], n(a.drawdown_percent.q50), n(a.drawdown_percent.q95), `${n(a.over_limit.probability, 3)} (${range(a.over_limit.ci, 3)})`, n(a.over_limit.mcse, 4), n(a.underwater_days.q95, 0)]))} />
          <p className="note">Rezim: {result.regimes.rule}. {result.regimes.note}</p>
          <Grid name="Rezim" head={['Fold', 'Keadaan', 'Hari', 'Porsi', 'Episode', 'Peluang', 'Δ bp/hari']}
            rows={result.regimes.folds.flatMap((f) => Object.entries(f.states).map(([name, s]) => [f.fold, name, s.days, n(s.share, 2), s.episodes, s.opportunities, n(s.mean_delta_bp)]))} />
        </div>
      )}
    </section>
  )
}

interface PortfolioDay { fold: number; session_date: string; equity_close: number; margin: number; residual: number; contribution: Record<string, number> }
interface PortfolioArm {
  days: PortfolioDay[]; independent_sleeves_pnl: number; contribution: Record<string, { pnl: number; fills: number }>
  totals: { pnl: number; fills: number; costs: number; max_drawdown_percent: number; recovery_days: number; turnover: number; turnover_target: number; max_concentration: number; min_margin_level: number | null; rejected: Record<string, number> }
}
interface PortfolioResult {
  symbols: string[]; arms: Record<string, PortfolioArm>; stress: Record<string, number>; warnings: string[]
  paired: { estimate: number; ci_low: number; ci_high: number; n: number; population?: LabPopulation }
  folds: { fold: number; weights: Record<string, { weights: Record<string, number>; fallback: string | null }> }[]
}

function Portfolio({ protocols }: { protocols: LabProtocol[] }) {
  const [ids, setIds] = useState<string[]>([])
  const [capital, setCapital] = useState('10000')
  const [allocation, setAllocation] = useState('equal')
  const [sizing, setSizing] = useState('fixed')
  const [arm, setArm] = useState('bos')
  const [point, setPoint] = useState<number | null>(null)
  const study = useStudy<PortfolioResult>()
  const result = study.result
  const days = result?.arms[arm].days ?? []
  const equities = days.map((d) => d.equity_close)
  const low = Math.min(...equities), span = Math.max(...equities) - low || 1
  return (
    <section aria-label="Portofolio">
      <p className="note">Satu saldo untuk semua simbol. Pilih 2 sampai 4 protokol beku dengan simbol berbeda.</p>
      {protocols.map((p) => <CheckBoxItem key={p.id} label={label(p)} checked={ids.includes(p.id)} onChange={(on) => { setIds(on ? [...ids, p.id] : ids.filter((x) => x !== p.id)); study.clear() }} />)}
      <label>Modal bersama<Input size="small" type="number" aria-label="Modal bersama" value={capital} onChange={(e) => { setCapital(e.target.value); study.clear() }} /></label>
      <Dropdown label="Sizing" value={sizing} options={[{ value: 'fixed', label: 'Lot tetap' }, { value: 'risk', label: 'Risiko 1% × bobot' }]} onChange={(v) => { setSizing(v); if (v === 'fixed') setAllocation('equal'); study.clear() }} />
      <Dropdown label="Alokasi" value={allocation} options={[{ value: 'equal', label: '1/N' }, { value: 'min_variance', label: 'Minimum variance (butuh risiko)' }]} onChange={(v) => { setAllocation(v); if (v === 'min_variance') setSizing('risk'); study.clear() }} />
      <Button size="small" variant="primary" disabled={study.busy || ids.length < 2} onClick={() => { setPoint(null); void study.compute('portfolios', { protocol_ids: ids, capital: Number(capital), sizing, allocation }) }}>Uji portofolio</Button>
      {study.status}
      {result && (
        <div data-testid="portfolio-result">
          <Warnings items={result.warnings} />
          <p data-testid="portfolio-delta">Δ bp/hari (B − C): {n(result.paired.estimate)} · CI 95% (deskriptif) {n(result.paired.ci_low)} … {n(result.paired.ci_high)} · {result.paired.n} hari total</p>
          <Population of={result.paired.population} />
          <p className="note">{Object.entries(result.stress).map(([k, v]) => `${k}: ${n(v)}`).join(' · ')}</p>
          <Grid name="Rekening" head={['Lengan', 'Bersih', 'Sleeve terpisah', 'Fill', 'Biaya', 'Maks DD %', 'Pulih (hari)', 'Turnover', 'Konsentrasi', 'Margin level min', 'Ditolak/diperkecil']}
            rows={Object.entries(result.arms).map(([k, a]) => [ARM[k], n(a.totals.pnl), n(a.independent_sleeves_pnl), a.totals.fills, n(a.totals.costs), n(a.totals.max_drawdown_percent), a.totals.recovery_days, n(a.totals.turnover), n(a.totals.max_concentration), n(a.totals.min_margin_level), Object.entries(a.totals.rejected).map(([r, c]) => `${r} ${c}`).join(', ') || '–'])} />
          <Grid name="Bobot" head={['Fold', 'Lengan', 'Bobot', 'Catatan']}
            rows={result.folds.flatMap((f) => Object.entries(f.weights).map(([k, w]) => [f.fold, ARM[k], Object.entries(w.weights).map(([s, v]) => `${s} ${n(v)}`).join(' · '), w.fallback ? `fallback 1/N: ${w.fallback}` : '–']))} />
          <Dropdown label="Rekening" value={arm} options={[{ value: 'bos', label: 'BOS' }, { value: 'control', label: 'Kontrol' }]} onChange={(v) => { setArm(v); setPoint(null) }} />
          {days.length > 1 && (
            <figure className="lab-figure">
              <figcaption>Ekuitas harian (tiap fold mulai dari modal yang sama); klik titik untuk rekonsiliasi</figcaption>
              <svg viewBox="0 0 640 128" role="img" aria-label="Ekuitas portofolio" data-testid="equity-chart">
                <polyline className="series" points={days.map((d, i) => `${8 + (i / (days.length - 1)) * 624},${8 + (1 - (d.equity_close - low) / span) * 112}`).join(' ')} />
                {days.map((d, i) => <circle key={i} className="hit" r="6" cx={8 + (i / (days.length - 1)) * 624} cy={8 + (1 - (d.equity_close - low) / span) * 112} onClick={() => setPoint(i)}><title>{d.session_date}: {n(d.equity_close)}</title></circle>)}
              </svg>
            </figure>
          )}
          {point !== null && days[point] && (
            <p data-testid="reconciliation">{days[point].session_date} (fold {days[point].fold}): ekuitas {n(days[point].equity_close)} = modal + {Object.entries(days[point].contribution).map(([s, v]) => `${s} ${n(v)}`).join(' + ')} · margin {n(days[point].margin)} · residu {n(days[point].residual, 6)}</p>
          )}
        </div>
      )}
    </section>
  )
}

interface Plan {
  id: string; status: string; complete: boolean; promotable: boolean; stopped_because: string | null; reserved_jobs: number
  spent: { jobs: number; cpu_seconds: number; elapsed_seconds: number }; counts: Record<string, number>
  manifest: { budget: { jobs: number; cpu_seconds: number; elapsed_seconds: number } }
  items: { position: number; protocol_id: string; status: string; reason: string | null; dedup_of: string | null; tries: number }[]
}
interface Manifest { approval_digest: string; manifest: { items: { protocol_id: string; jobs: number }[] } }

function Queue({ protocols, onChanged }: { protocols: LabProtocol[]; onChanged: () => void }) {
  const [ids, setIds] = useState<string[]>([])
  const [jobs, setJobs] = useState('500')
  const [shown, setShown] = useState<Manifest | null>(null)
  const [plans, setPlans] = useState<Plan[]>([])
  const { job, run, cancel } = useJob()
  const { busy, error, ask, reset } = useAsk()
  const reload = useCallback(() => api.labPlans<Plan[]>().then(setPlans).catch(() => undefined), [])
  useEffect(() => { void reload() }, [reload])
  const running = busy || plans.some((p) => p.status === 'running')
  useEffect(() => {
    if (!running) return
    const timer = setInterval(() => void reload(), 2000)
    return () => clearInterval(timer)
  }, [running, reload])
  const body = () => ({ protocol_ids: ids, budget: { jobs: Number(jobs), cpu_seconds: 7200, elapsed_seconds: 3600 } })
  const changed = () => { reset(); setShown(null) }
  return (
    <section aria-label="Antrean">
      <p className="note">Daftar uji tetap. Persetujuan berlaku untuk manifest persis ini; perubahan apa pun membatalkannya. Tidak ada tombol final.</p>
      {protocols.map((p) => <CheckBoxItem key={p.id} label={label(p)} checked={ids.includes(p.id)} onChange={(on) => { setIds(on ? [...ids, p.id] : ids.filter((x) => x !== p.id)); changed() }} />)}
      <label>Budget job<Input size="small" type="number" aria-label="Budget job" value={jobs} onChange={(e) => { setJobs(e.target.value); changed() }} /></label>
      <Button size="small" variant="secondary" disabled={!ids.length || busy} onClick={() => ask(async (current) => { const found = await api.labPlanPreview<Manifest>(body()); if (current()) setShown(found) })}>Periksa manifest</Button>
      {shown && (
        <>
          <p data-testid="manifest">{shown.manifest.items.length} item · {shown.manifest.items.reduce((s, i) => s + i.jobs, 0)} job terburuk · digest {shown.approval_digest.slice(0, 12)}</p>
          <Button size="small" variant="primary" disabled={busy} onClick={() => ask(async () => { await api.labPlanSubmit({ ...body(), approval_digest: shown.approval_digest }, crypto.randomUUID()); setShown(null); await reload() })}>Setujui manifest ini</Button>
        </>
      )}
      {error && <Callout variant="danger" description={error} />}
      {job && <JobProgress job={job} label="Antrean" onCancel={cancel} />}
      {plans.map((p) => (
        <div key={p.id} data-testid="plan-row">
          <p><b>Rencana {p.id.slice(0, 6)}</b> · <span data-testid="plan-status">{p.status}</span>{p.stopped_because && ` · ${p.stopped_because}`} · job {p.spent.jobs}/{p.manifest.budget.jobs} · CPU {n(p.spent.cpu_seconds, 1)} s · {p.complete ? 'keluarga lengkap' : 'keluarga belum lengkap'} · {p.promotable ? 'boleh masuk tinjauan' : 'belum boleh dipromosikan (inferensi deskriptif atau bukti belum cukup)'}</p>
          <p className="note">{Object.entries(p.counts).map(([k, v]) => `${k} ${v}`).join(' · ')}</p>
          <Grid name={`Item ${p.id}`} head={['#', 'Protokol', 'Status', 'Alasan / duplikat', 'Coba']}
            rows={p.items.map((i) => [i.position + 1, i.protocol_id.slice(0, 6), i.status, i.reason ?? i.dedup_of ?? '–', i.tries])} />
          {(p.status === 'approved' || p.status === 'interrupted') && <Button size="extra-small" variant="primary" disabled={busy} onClick={() => ask(async () => { try { await run('lab-plan', { plan_id: p.id }) } finally { await reload(); onChanged() } })}>Jalankan antrean</Button>}
          {['approved', 'running', 'interrupted'].includes(p.status) && <Button size="extra-small" variant="secondary" onClick={() => void api.labPlanCancel(p.id).then(reload)}>Batalkan rencana</Button>}
        </div>
      ))}
    </section>
  )
}

interface Evidence { id: string; kind: string; arm: string; n: number; quality: string; source_id: string; value: number; unit: string; population?: LabPopulation }
interface Draft {
  id: string; action: 'draft' | 'abstain' | 'rejected' | 'withheld'; reason?: string; engine: string; limits: string
  claims?: { evidence_id: string; text: string }[]; diff?: Record<string, [number, number]>
}
const MAX_PICKED = 10 // the server's limit per draft
const ABSTAIN: Record<string, string> = {
  no_evidence: 'tidak ada bukti yang dipilih', insufficient_evidence: 'bukti belum cukup',
  contradictory_evidence: 'bukti saling bertentangan', out_of_range: 'perubahan di luar rentang',
}

function Assist({ protocols, onChanged }: { protocols: LabProtocol[]; onChanged: () => void }) {
  const [chosen, setChosen] = useState('')
  const [intent, setIntent] = useState('shorter_wait')
  const [engine, setEngine] = useState('rules')
  const [catalog, setCatalog] = useState<Evidence[]>([])
  const [picked, setPicked] = useState<string[]>([])
  const [draft, setDraft] = useState<Draft | null>(null)
  const [saved, setSaved] = useState('')
  const { busy, error, ask, reset } = useAsk()
  const { error: catalogError, ask: askCatalog } = useAsk()
  const parent = chosen || protocols[0]?.id || ''
  const clear = () => { reset(); setDraft(null); setSaved('') }
  useEffect(() => {
    setCatalog([]); setPicked([]); clear()
    if (parent) void askCatalog(async (shown) => { const rows = await api.labEvidence<Evidence[]>(parent); if (shown()) setCatalog(rows) })
  }, [parent])
  return (
    <section aria-label="Asisten">
      <p className="note">Draf satu perubahan dari bukti. Tidak menjalankan, tidak membekukan, tidak memberi saran transaksi.</p>
      <Dropdown label="Induk" value={parent} placeholder="(belum ada protokol beku)" options={protocols.map((p) => ({ value: p.id, label: label(p) }))} onChange={setChosen} />
      <Dropdown label="Niat" value={intent} options={[{ value: 'shorter_wait', label: 'Tunggu BOS lebih singkat' }, { value: 'longer_wait', label: 'Tunggu BOS lebih lama' }]} onChange={(v) => { setIntent(v); clear() }} />
      <Dropdown label="Mesin draf" value={engine} options={[{ value: 'rules', label: 'Aturan tetap' }, { value: 'local-model', label: 'Model lokal (opsional)' }]} onChange={(v) => { setEngine(v); clear() }} />
      {catalog.map((e) => <CheckBoxItem key={e.id} label={`${e.kind} · ${n(e.value, 4)} ${e.unit} · n ${e.n}${e.population ? ` dari ${e.population.days_total} hari (${e.population.days_excluded} dikecualikan${e.population.fallback ? ', fallback' : ''})` : ''} · ${e.quality}${['ci', 'p_adj'].includes(e.kind) ? ' · deskriptif' : ''} · ${e.id}`} checked={picked.includes(e.id)} onChange={(on) => { if (on && picked.length >= MAX_PICKED) return; setPicked(on ? [...picked, e.id] : picked.filter((x) => x !== e.id)); clear() }} />)}
      {picked.length >= MAX_PICKED && <p className="note">Maksimal {MAX_PICKED} bukti per draf.</p>}
      <Button size="small" variant="primary" disabled={busy || !parent} onClick={() => ask(async (shown) => { const found = await api.labDraftAsk<Draft>({ parent_id: parent, intent, engine, evidence_ids: picked }); if (shown()) { setDraft(found); setSaved('') } })}>Buat draf</Button>
      {(error || catalogError) && <Callout variant="danger" description={error || catalogError} />}
      {draft && (
        <div data-testid="assist-result">
          {draft.action === 'abstain' && <Callout variant="info" description={`Abstain: ${ABSTAIN[draft.reason ?? ''] ?? draft.reason}`} />}
          {draft.action === 'withheld' && <Callout variant="info" description="Hasil disembunyikan: sumber buktinya tidak boleh dibaca lagi (periode disegel)." />}
          {draft.action === 'rejected' && <Callout variant="danger" description={`Jawaban ditolak validator: ${draft.reason}`} />}
          {draft.action === 'draft' && (
            <>
              <p data-testid="assist-diff">{Object.entries(draft.diff ?? {}).map(([k, [a, b]]) => `${k}: ${a} → ${b}`).join(', ')}</p>
              <ul>{draft.claims?.map((c) => <li key={c.evidence_id}>{c.text} <span className="note">[{c.evidence_id}]</span></li>)}</ul>
              <p className="note">{draft.limits}</p>
              <Button size="small" variant="secondary" disabled={!!saved || busy} onClick={() => ask(async () => { const child = await api.labDraftSave(draft.id); setSaved(child.id); onChanged() })}>Simpan sebagai draf</Button>
              {saved && <p data-testid="assist-saved">Draf anak {saved.slice(0, 6)} tersimpan; periksa dan bekukan di Eksperimen.</p>}
            </>
          )}
        </div>
      )}
    </section>
  )
}

/** Q6-Q10: research on top of the frozen experiments. */
export function LabResearch({ view, protocols, onChanged }: { view: Exclude<LabViewName, 'experiment'>; protocols: LabProtocol[]; onChanged: () => void }) {
  const frozen = frozenOnly(protocols)
  if (view === 'factors') return <Factors protocols={frozen} />
  if (view === 'robustness') return <Robustness protocols={frozen} />
  if (view === 'portfolio') return <Portfolio protocols={frozen} />
  if (view === 'queue') return <Queue protocols={frozen} onChanged={onChanged} />
  return <Assist protocols={frozen} onChanged={onChanged} />
}
