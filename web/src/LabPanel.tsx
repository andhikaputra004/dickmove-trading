import { useCallback, useEffect, useRef, useState } from 'react'
import { api, type Candle, type Dataset, type LabAuditRow, type LabDraft, type LabEvent, type LabPlan, type LabProtocol, type LabView } from './api'
import { formatNumber, formatPrice, formatTime } from './format'
import { JobProgress } from './JobProgress'
import { useJob } from './jobs'
import { LabResearch, VIEWS, type LabViewName } from './LabResearch'
import { CumulativeDiff, FoldDiagram, Population, SetupChart } from './LabCharts'
import { Button, Callout, Dropdown, Input, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui'

export const LAB_STATUS: Record<string, string> = { draft: 'Draf', frozen: 'Beku', running: 'Berjalan', reviewed: 'Ditinjau', failed: 'Gagal' }
export const VERDICT: Record<string, string> = { insufficient: 'Belum cukup bukti', not_passed: 'Tidak lolos gerbang', review: 'Lanjut ke tinjauan manusia', descriptive: 'Deskriptif saja (inferensi belum terkalibrasi)' }
export const STEPS: Record<string, string> = { sweep: 'Sweep H1', h4_context: 'Searah H4', pivot_valid: 'Pivot valid', bos: 'BOS', order: 'Order', fill: 'Fill' }
/** reason -> what kind of "no" it is: it did not happen, it is not known yet, or the data cannot say */
export const REASONS: Record<string, [string, string]> = {
  two_sided: ['tidak terjadi', 'sweep dua sisi'], h4_neutral: ['tidak terjadi', 'H4 netral'], against_h4: ['tidak terjadi', 'berlawanan dengan H4'],
  no_pivot: ['tidak terjadi', 'tanpa pivot M15'], locked_out: ['tidak terjadi', 'masih dalam kunci 24 bar'], no_bos: ['tidak terjadi', 'BOS tidak muncul'],
  invalidated: ['tidak terjadi', 'batal: tutup melewati wick'], breached_sl: ['tidak terjadi', 'ditolak: stop sudah terlewati'], size_or_margin: ['tidak terjadi', 'ditolak: ukuran/margin'],
  censored: ['belum diketahui', 'data habis saat menunggu'], horizon: ['belum diketahui', 'melewati batas fold'],
  h4_unknown: ['tidak tersedia', 'H4 belum cukup'], unavailable: ['tidak tersedia', 'M15 hilang saat H1 tutup'], gap: ['tidak tersedia', 'gap data saat menunggu'],
}
export const reasonText = (reason: string | null) => (reason && REASONS[reason] ? `${REASONS[reason][0]} · ${REASONS[reason][1]}` : reason ?? '')

/** What was known at `until`; at the decision itself, nothing about how the order went. */
export function knownEvents(events: LabEvent[], until: number, atDecision: boolean) {
  return events.filter((e) => e.available_at <= until && !(atDecision && ['fill', 'order_rejected', 'exit'].includes(e.type)))
}

/** One row per opportunity of an arm: how far it got. */
export function opportunities(events: LabEvent[], arm: string) {
  const out = new Map<string, LabEvent[]>()
  for (const event of events) {
    if (event.arm !== arm) continue
    const key = `${event.fold}:${event.setup_id}`
    out.set(key, [...(out.get(key) ?? []), event])
  }
  return [...out.entries()].map(([key, list]) => {
    const last = list[list.length - 1]
    const state = last.type === 'exit' ? `keluar (${last.reason}), ${formatNumber(last.pnl ?? 0)}` : last.type === 'fill' ? 'terisi' : reasonText(last.reason) || last.type
    return { key, sweep: list[0], events: list, state, reason: last.type === 'exit' || last.type === 'fill' ? 'filled' : last.reason ?? last.type }
  })
}

const field = (draft: LabDraft, path: string) => path.split('.').reduce<unknown>((o, k) => (o as Record<string, unknown>)[k], draft)

function changed(draft: LabDraft, path: string, value: unknown): LabDraft {
  const [head, ...rest] = path.split('.')
  return rest.length ? { ...draft, [head]: changed((draft as never)[head], rest.join('.'), value) } : { ...draft, [head]: value }
}

export function newDraft(dataset: Dataset): LabDraft {
  const symbol = dataset.symbol.toUpperCase().replace(/[^A-Z0-9]/g, '')
  const gold = symbol.startsWith('XAU') || symbol.startsWith('GOLD')
  const silver = symbol.startsWith('XAG') || symbol.startsWith('SILVER')
  const fx = /^(USD|EUR|GBP|JPY|CHF|AUD|NZD|CAD){2}/.test(symbol)
  return {
    name: 'H1 sweep + M15 BOS', hypothesis: 'Menunggu BOS M15 setelah sweep H1 menambah perubahan ekuitas bersih harian dalam konteks H4 yang sama.',
    dataset_id: dataset.id, holdout_fraction: 0.2,
    rule: { wait_bars: 8, hold_bars: 24, lockout_bars: 24, target_r: 1 },
    costs: { spread: gold ? 0.2 : 0, slippage: gold ? 0.05 : 0, commission: 0, swap_long: 0, swap_short: 0 },
    account: { capital: 10000, lots: 0.1, contract_size: gold ? 100 : silver ? 5000 : fx ? 100000 : 1, fx_rate: 0 },
    folds: { n_folds: 5, train_ratio: 0.7, embargo_bars: 24 },
    criteria: { delta_bp: 0, max_drawdown_percent: 20, min_fills: 30, block_days: 5, replicates: 10000, seed: 1729 },
  }
}

const FIELDS: [string, string][] = [
  ['rule.wait_bars', 'Tunggu BOS (bar M15)'], ['rule.hold_bars', 'Keluar setelah (bar)'], ['rule.target_r', 'Target (R)'],
  ['costs.spread', 'Spread (harga)'], ['costs.slippage', 'Slippage (harga)'], ['costs.commission', 'Komisi per lot'],
  ['account.capital', 'Modal'], ['account.lots', 'Lot'], ['account.contract_size', 'Ukuran kontrak'], ['account.fx_rate', 'Kurs kuotasi ke akun (0 = otomatis)'],
  ['folds.n_folds', 'Jumlah fold'], ['holdout_fraction', 'Porsi holdout'], ['criteria.delta_bp', 'δ (bp/hari)'],
  ['criteria.max_drawdown_percent', 'Batas drawdown %'], ['criteria.min_fills', 'Min. fill per lengan per fold'], ['criteria.replicates', 'Replikasi bootstrap'],
]

export function DraftForm({ draft, onChange }: { draft: LabDraft; onChange: (next: LabDraft) => void }) {
  return (
    <div className="lab-form">
      <label className="wide">Nama<Input size="small" aria-label="Nama protokol" value={draft.name} onChange={(e) => onChange({ ...draft, name: e.target.value })} /></label>
      <label className="wide">Hipotesis<Input size="small" aria-label="Hipotesis" value={draft.hypothesis} onChange={(e) => onChange({ ...draft, hypothesis: e.target.value })} /></label>
      {FIELDS.map(([path, label]) => (
        <label key={path}>{label}
          <Input size="small" type="number" step="any" aria-label={label} defaultValue={String(field(draft, path))} onChange={(e) => e.target.value !== '' && onChange(changed(draft, path, Number(e.target.value)))} />
        </label>
      ))}
    </div>
  )
}

/** What freezing will fix, shown before the button. */
export function PlanView({ draft, plan }: { draft: LabDraft; plan: LabPlan }) {
  return (
    <section data-testid="plan" aria-label="Spesifikasi">
      <p><b>Kontrol C:</b> masuk di open M1 pertama setelah H1 sweep tutup. <b>Perlakuan B:</b> sama, tetapi menunggu close M15 melewati pivot (bar 1–{draft.rule.wait_bars}). Selisihnya hanya syarat BOS.</p>
      <p>{plan.symbol} · biaya: spread {draft.costs.spread}, slippage {draft.costs.slippage}, komisi {draft.costs.commission} (diuji juga 1,5× dan 2×) · tick {plan.tick} · percobaan keluarga sejauh ini: <b data-testid="family-trials">{plan.family_trials}</b>{plan.changed.length > 0 && ` · berubah dari induk: ${plan.changed.join(', ')}`}</p>
      {plan.suggested_contract_size !== null && plan.suggested_contract_size !== draft.account.contract_size && <Callout variant="warning" description={`Ukuran kontrak ${draft.account.contract_size} berbeda dari standar ${plan.symbol} (${plan.suggested_contract_size}).`} />}
      {!draft.costs.spread && !draft.costs.slippage && !draft.costs.commission && <Callout variant="warning" description="Semua biaya nol: hasil bersih akan sama dengan gross." />}
      {plan.folds && <FoldDiagram folds={plan.folds} holdoutStart={plan.holdout_start} holdoutEnd={plan.holdout_end} />}
      <Callout variant="warning" description={`Membekukan menyegel ${plan.symbol} dari ${formatTime(plan.holdout_start)} UTC sampai ${formatTime(plan.holdout_end)} di seluruh aplikasi (chart, backtest, replay). Lab tidak punya tombol untuk membuka segel.`} />
      {(plan.seen_before.runs.length > 0 || plan.seen_before.final_evaluations.length > 0) && <Callout variant="danger" description={`Periode holdout sudah pernah terlihat (${plan.seen_before.runs.length} run, ${plan.seen_before.final_evaluations.length} evaluasi final): tidak lagi blind.`} />}
    </section>
  )
}

export function Results({ view }: { view: LabView }) {
  const e = view.evidence
  if (!e) return <Callout variant={view.attempt.status === 'failed' ? 'danger' : 'info'} description={view.attempt.status === 'failed' ? `Percobaan gagal: ${view.attempt.error}` : `Percobaan ${view.attempt.status}.`} />
  const n = (v: number | null) => formatNumber(v, 2)
  const folds = view.folds ?? []
  return (
    <section data-testid="lab-results" aria-label="Hasil">
      <h5 data-testid="verdict">{VERDICT[e.verdict.outcome]}</h5>
      {e.verdict.reasons.length > 0 && <p className="note">{e.verdict.reasons.join(' · ')}</p>}
      <div className="stats">
        <div><small>Δ bp/hari (B − C)</small><b data-testid="delta">{n(e.primary.estimate)}</b></div>
        <div><small>CI 95% (deskriptif)</small><b data-testid="ci">{n(e.primary.ci_low)} … {n(e.primary.ci_high)}</b></div>
        <div><small>p Holm ({e.comparisons} varian, deskriptif)</small><b data-testid="p-adj">{formatNumber(e.p_adj, 4)}</b></div>
        <div><small>Stres 1,5× / 2×</small><b>{n(e.stress['x1.5'])} / {n(e.stress.x2)}</b></div>
        <div><small>Hari uji (total)</small><b>{e.primary.n}</b></div>
      </div>
      <Population of={e.primary.population} />
      <p className="note">Sensitivitas panjang batch: {Object.entries(e.sensitivity).map(([days, s]) => `${days} hari: ${n(s.ci_low)} … ${n(s.ci_high)}${s.population?.days_excluded ? ` (${s.population.days_excluded} hari dikecualikan)` : ''}`).join(' · ')}{e.fragile && ' · RAPUH: kesimpulan bergantung pada panjang batch'}. CI dan p belum lolos kalibrasi null. Data pengembangan saja, bukan klaim edge.</p>
      {e.autocorrelation > 0.2 && <Callout variant="warning" description={`Autokorelasi harian lag-1 ${n(e.autocorrelation)}: CI cenderung terlalu sempit pada data yang saling bergantung.`} />}
      <CumulativeDiff days={e.daily_diff} />
      <Table aria-label="Funnel">
        <TableHeader><TableRow><TableHead>Langkah</TableHead><TableHead>Kontrol</TableHead><TableHead>BOS</TableHead></TableRow></TableHeader>
        <TableBody>{Object.entries(STEPS).map(([key, label]) => (
          <TableRow key={key}><TableCell>{label}</TableCell>
            {(['control', 'bos'] as const).map((arm) => <TableCell key={arm}><span data-testid={`funnel-${arm}-${key}`}>{view.funnel?.[arm].steps[key] ?? '–'}</span></TableCell>)}
          </TableRow>
        ))}</TableBody>
      </Table>
      <Table aria-label="Per fold">
        <TableHeader><TableRow>{['Fold', 'Setup train', 'Lengan', 'Fill', 'Gross', 'Spread', 'Slippage', 'Komisi', 'Swap', 'Bersih', 'Maks DD %', 'Exposure %'].map((h) => <TableHead key={h}>{h}</TableHead>)}</TableRow></TableHeader>
        <TableBody>{folds.flatMap((f) => (['control', 'bos'] as const).map((arm) => {
          const a = f.arms[arm].base
          return (
            <TableRow key={`${f.fold}-${arm}`}><TableCell>{f.fold}</TableCell><TableCell>{f.train_accepted}</TableCell><TableCell>{arm === 'bos' ? 'BOS' : 'Kontrol'}</TableCell><TableCell>{a.fills}</TableCell>
              {[a.gross, a.spread_cost, a.slippage_cost, a.commission, a.swap, a.pnl, a.max_drawdown_percent, a.exposure * 100].map((v, i) => <TableCell key={i}>{n(v)}</TableCell>)}
            </TableRow>
          )
        }))}</TableBody>
      </Table>
    </section>
  )
}

function Opportunities({ events, datasetId, onReplay }: { events: LabEvent[]; datasetId: string; onReplay: (datasetId: string, time: number) => void }) {
  const [arm, setArm] = useState('bos')
  const [reason, setReason] = useState('all')
  const [limit, setLimit] = useState(30)
  const [open, setOpen] = useState<string | null>(null)
  const [atDecision, setAtDecision] = useState(true)
  const [candles, setCandles] = useState<Candle[]>([])
  const all = opportunities(events, arm)
  const rows = all.filter((o) => reason === 'all' || o.reason === reason)
  const counts = all.reduce<Record<string, number>>((out, o) => ({ ...out, [o.reason]: (out[o.reason] ?? 0) + 1 }), {})
  const current = all.find((o) => o.key === open) ?? null
  // the evidence time: the first decision this arm took about the opportunity
  const decided = current ? (current.events.find((e) => e.type !== 'sweep' && e.type !== 'exit' && e.type !== 'fill') ?? current.sweep).available_at : null
  const shownUntil = current && decided !== null ? (atDecision ? decided : current.events[current.events.length - 1].available_at) : null
  const wanted = useRef(0)
  useEffect(() => {
    if (shownUntil === null) return
    const request = ++wanted.current
    setCandles([])
    // bars that opened before the moment are the ones closed by then
    api.candles(datasetId, { timeframe: 'M15', before: shownUntil, limit: 90, day_tz: 'America/New_York', day_hour: 17 })
      .then((page) => request === wanted.current && setCandles(page.candles)).catch(() => undefined)
  }, [datasetId, shownUntil])
  return (
    <section aria-label="Peluang">
      <h5>Peluang ({rows.length})</h5>
      <Dropdown label="Lengan" value={arm} options={[{ value: 'bos', label: 'BOS' }, { value: 'control', label: 'Kontrol' }]} onChange={(v) => { setArm(v); setReason('all'); setOpen(null) }} />
      <Dropdown label="Status peluang" value={reason} options={[{ value: 'all', label: `Semua (${all.length})` }, ...Object.entries(counts).map(([value, n]) => ({ value, label: `${value === 'filled' ? 'terisi' : reasonText(value)} (${n})` }))]} onChange={setReason} />
      <Table aria-label="Daftar peluang">
        <TableHeader><TableRow><TableHead>Sweep H1 tutup (UTC)</TableHead><TableHead>Fold</TableHead><TableHead>Arah</TableHead><TableHead>Status</TableHead></TableRow></TableHeader>
        <TableBody>{rows.slice(0, limit).map((o) => (
          <TableRow key={o.key} data-testid="opportunity">
            <TableCell><Button size="extra-small" variant="tertiary" aria-expanded={open === o.key} onClick={() => { setOpen(open === o.key ? null : o.key); setAtDecision(true) }}>{formatTime(o.sweep.observed_at)}</Button></TableCell>
            <TableCell>{o.sweep.fold}</TableCell><TableCell>{o.sweep.direction === 1 ? 'long' : o.sweep.direction === -1 ? 'short' : 'dua sisi'}</TableCell><TableCell>{o.state}</TableCell>
          </TableRow>
        ))}</TableBody>
      </Table>
      {rows.length > limit && <Button size="extra-small" variant="secondary" onClick={() => setLimit(limit + 30)}>Muat lagi</Button>}
      {current && shownUntil !== null && decided !== null && (
        <div data-testid="evidence">
          <p>Waktu bukti {formatTime(decided)} UTC · H4 terakhir tutup {current.sweep.htf_end ? formatTime(current.sweep.htf_end) : 'belum ada'} (high {formatPrice(current.sweep.htf_high)}, low {formatPrice(current.sweep.htf_low)})</p>
          <SetupChart candles={candles} levels={[
            { label: 'H4 high', value: current.sweep.htf_high }, { label: 'H4 low', value: current.sweep.htf_low }, { label: 'Level H1', value: current.sweep.level },
            { label: 'Wick H1', value: current.sweep.wick }, { label: 'Pivot M15', value: current.sweep.pivot_price },
          ]} />
          <Button size="extra-small" variant="secondary" onClick={() => setAtDecision(!atDecision)}>{atDecision ? 'Tampilkan sampai akhir peluang' : 'Kembali ke waktu keputusan'}</Button>
          <Button size="extra-small" variant="secondary" onClick={() => onReplay(datasetId, decided - 15 * 60_000)}>Putar di chart</Button>
          <ul>{knownEvents(current.events, shownUntil, atDecision).map((e) => <li key={e.seq}>{formatTime(e.available_at)} · {e.type}{e.reason && e.reason !== e.type ? ` · ${reasonText(e.reason)}` : ''}{e.price != null ? ` · ${formatPrice(e.price)}` : ''}</li>)}</ul>
        </div>
      )}
    </section>
  )
}

/** Quant Lab: freeze a control vs BOS protocol, run it on development data, inspect every opportunity. */
export function LabPanel({ dataset, onReplay, onSealed }: { dataset: Dataset; onReplay: (datasetId: string, time: number) => void; onSealed: () => void }) {
  const [protocols, setProtocols] = useState<LabProtocol[]>([])
  const [selected, setSelected] = useState<string | null>(null)
  const [draft, setDraft] = useState<LabDraft>(() => newDraft(dataset))
  const [plan, setPlan] = useState<LabPlan | null>(null)
  const [view, setView] = useState<LabView | null>(null)
  const [events, setEvents] = useState<LabEvent[]>([])
  const [audit, setAudit] = useState<LabAuditRow[]>([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [tab, setTab] = useState<LabViewName>('experiment')
  const { job, run, cancel } = useJob()
  const current = protocols.find((p) => p.id === selected) ?? null
  const latest = useRef<string | null>(null)
  /** goes up whenever the panel shows something else or the form changes: late answers are then dropped */
  const scope = useRef(0)
  const [form, setForm] = useState(0)

  /** Another draft in the form: remount the inputs and forget what was asked for the old one. */
  function replaceDraft(next: LabDraft) {
    scope.current++
    latest.current = null
    setDraft(next); setForm((n) => n + 1); setPlan(null); setView(null); setEvents([]); setAudit([]); setError('')
  }

  const reload = useCallback(() => api.labProtocols().then(setProtocols).catch((e: Error) => setError(e.message)), [])
  useEffect(() => { void reload() }, [reload])
  useEffect(() => { if (!selected) replaceDraft(newDraft(dataset)) }, [dataset.id])

  async function showAttempt(id: string) {
    latest.current = id
    setView(null); setEvents([])
    try {
      const found = await api.labAttempt(id)
      const rows = found.evidence ? await api.labEvents(id) : []
      if (latest.current === id) { setView(found); setEvents(rows) }
    } catch (e) { if (latest.current === id) setError((e as Error).message) }
  }

  function open(protocol: LabProtocol) {
    setSelected(protocol.id); replaceDraft(protocol.draft); setPlan(protocol.frozen?.plan ?? null)
    const last = protocol.attempts[protocol.attempts.length - 1]
    if (last) void showAttempt(last.id)
  }
  const startNew = () => { setSelected(null); replaceDraft(newDraft(dataset)) }

  /** `action` gets `shown()`, false once the panel moved on: a late answer must not land on something else. */
  const act = async (action: (shown: () => boolean) => Promise<void>) => {
    const asked = scope.current
    const shown = () => scope.current === asked
    setBusy(true); setError('')
    try { await action(shown) } catch (e) { if (shown()) setError(e instanceof Error ? e.message : String(e)) }
    await reload(); setBusy(false)
  }
  const inspect = () => act(async (shown) => {
    const saved = current?.status === 'draft' ? await api.labUpdate(current.id, draft) : await api.labCreate(draft)
    if (!shown()) return
    setSelected(saved.id); setPlan(null)
    const found = await api.labPreview(saved.id)
    if (shown()) setPlan(found)
  })
  const freeze = () => act(async () => { await api.labFreeze(current!.id); onSealed() })
  const execute = () => act(async (shown) => {
    const result = await run<{ attempt_id: string }>('lab', { protocol_id: current!.id, idempotency_key: crypto.randomUUID() })
    if (result && shown()) await showAttempt(result.attempt_id)
  })
  const duplicate = () => act(async (shown) => {
    const child = await api.labDuplicate(current!.id)
    if (shown()) { setSelected(child.id); replaceDraft(child.draft) }
  })
  const migrate = () => act(async (shown) => {
    const child = await api.labMigrate(current!.id)
    await reload()
    if (shown()) open(child)
  })
  const showAudit = () => act(async (shown) => { const rows = await api.labAudit(current!.id); if (shown()) setAudit(rows) })

  return (
    <div className="lab-panel" data-testid="lab">
      <aside aria-label="Daftar protokol">
        <Button size="small" variant="secondary" onClick={startNew}>Draf baru</Button>
        {protocols.map((p) => (
          <Button key={p.id} size="small" variant={p.id === selected ? 'primary' : 'tertiary'} onClick={() => open(p)}>
            {p.draft.name} · {LAB_STATUS[p.status]}{p.parent_id ? ' · anak' : ''}
          </Button>
        ))}
      </aside>
      <div className="lab-main">
        <h4>Quant Lab {current && <span data-testid="lab-status">· {LAB_STATUS[current.status]}</span>}</h4>
        <nav className="lab-actions" aria-label="Bagian Lab">
          {VIEWS.map(([value, text]) => <Button key={value} size="extra-small" variant={tab === value ? 'primary' : 'tertiary'} aria-pressed={tab === value} onClick={() => { setTab(value); if (value !== 'experiment') void reload() }}>{text}</Button>)}
        </nav>
        {error && <Callout variant="danger" description={error} />}
        {tab !== 'experiment' ? <LabResearch view={tab} protocols={protocols} onChanged={() => void reload()} />
        : (!current || current.status === 'draft') ? (
          <>
            <DraftForm key={form} draft={draft} onChange={(next) => { scope.current++; setDraft(next); setPlan(null) }} />
            <Button size="small" variant="secondary" disabled={busy} onClick={inspect}>Simpan &amp; periksa spesifikasi</Button>
            {plan && current && <><PlanView draft={draft} plan={plan} /><Button size="small" variant="primary" disabled={busy} onClick={freeze}>Bekukan</Button></>}
          </>
        ) : (
          <>
            <p><b>{current.draft.name}</b> — {current.draft.hypothesis}</p>
            {plan && <p className="note">{plan.symbol} · digest {current.frozen?.digest.slice(0, 12)} · holdout disegel dari {formatTime(plan.holdout_start)} UTC</p>}
            <div className="lab-actions">
            <Button size="small" variant="primary" disabled={busy || current.status === 'running'} onClick={execute}>Jalankan</Button>
            <Button size="small" variant="secondary" disabled={busy} onClick={duplicate}>Duplikasi jadi varian</Button>
            <Button size="small" variant="secondary" disabled={busy || current.status === 'running'} onClick={migrate} title="Bekukan ulang protokol yang sama persis pada mesin sekarang (bukan varian)">Migrasi mesin</Button>
            <Button size="small" variant="secondary" onClick={showAudit}>Jejak audit</Button>
            </div>
            {busy && job && <JobProgress job={job} label="Lab" onCancel={cancel} />}
            {current.attempts.length > 1 && <Dropdown label="Percobaan" value={view?.attempt.id ?? ''} options={current.attempts.map((a) => ({ value: a.id, label: `#${a.attempt_no} ${a.status} · ${formatTime(a.created)}` }))} onChange={(id) => void showAttempt(id)} />}
            {view && <Results view={view} />}
            {view?.evidence && (
              <>
                <p className="export-links">Ekspor: {[['manifest.json', 'Manifest'], ['events.csv', 'Event CSV'], ['daily.csv', 'Harian CSV']].map(([file, label]) => <a key={file} href={`/api/lab/attempts/${view.attempt.id}/${file}`} download>{label}</a>)}</p>
                <Opportunities key={view.attempt.id} events={events} datasetId={current.draft.dataset_id} onReplay={onReplay} />
              </>
            )}
            {audit.length > 0 && (
              <Table aria-label="Jejak audit Lab">
                <TableHeader><TableRow><TableHead>Waktu</TableHead><TableHead>Aksi</TableHead><TableHead>Rincian</TableHead></TableRow></TableHeader>
                <TableBody>{audit.map((r) => <TableRow key={r.seq} data-testid="lab-audit-row"><TableCell>{formatTime(r.ts * 1000)}</TableCell><TableCell>{r.action}</TableCell><TableCell>{JSON.stringify(r.detail).slice(0, 200)}</TableCell></TableRow>)}</TableBody>
              </Table>
            )}
          </>
        )}
      </div>
    </div>
  )
}
