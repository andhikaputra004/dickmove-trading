import { useCallback, useEffect, useRef, useState } from 'react'
import { formatNumber, formatTime, parseUtc } from './format'
import { paperApi, type PaperAttempt, type PaperCheck, type PaperDaily, type PaperEvent, type PaperProtocol } from './paperApi'
import { Button, Callout, Input, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui'

const MODE: Record<string, string> = { prospective: 'prospektif (jendela sesudah freeze)', exploration: 'eksplorasi (jendela sudah berjalan saat freeze)' }
const ARM: Record<string, string> = { control: 'C (langsung)', bos: 'B (tunggu BOS)' }
const money = (micro: number) => formatNumber(micro / 1e6)
const price = (ticks: number | null | undefined) => (ticks == null ? '–' : (ticks / 1e5).toFixed(5))

/** one line of the as-of timeline */
export function describe(e: PaperEvent): string {
  const who = e.arm ? `${ARM[e.arm] ?? e.arm}: ` : ''
  const side = (s?: number) => (s === 1 ? 'long' : s === -1 ? 'short' : 'dua sisi')
  if (e.kind === 'setup') return `Sweep H1 ${side(e.direction)}: ${e.status}`
  if (e.kind === 'bos') return `BOS: ${e.state}`
  if (e.kind === 'order') return `${who}order ${side(e.side)}`
  if (e.kind === 'skip') return `${who}tanpa order (${e.reason})`
  if (e.kind === 'order_cancelled') return `${who}order batal (${e.reason})`
  if (e.kind === 'fill') return `${who}terisi ${side(e.side)} di ${price(e.price)}`
  if (e.kind === 'exit') return `${who}keluar (${e.reason}) di ${price(e.price)}, kotor ${money(e.gross ?? 0)}`
  if (e.kind === 'gap') return `Lubang data ${e.minutes} menit: deteksi diputus`
  if (e.kind === 'command') return `Perintah ${e.name}: ${e.reason}`
  return e.kind
}

const eventTime = (e: PaperEvent) => e.sweep_end ?? e.time ?? e.at ?? e.decision_at ?? e.to ?? null

/** What is shown instead of an attempt whose data is sealed: the empty fields the server sends are not figures. */
export function SealedAttempt({ note }: { note?: string }) {
  return (
    <>
      <h3>TERSEGEL</h3>
      <Callout variant="danger" description={note ?? 'Periode final disegel.'} />
    </>
  )
}

function FreezeForm({ busy, onFreeze }: { busy: boolean; onFreeze: (draft: object) => void }) {
  const [form, setForm] = useState({ source: '', rights: '', capital: '10000', units: '1000', start: '', end: '', warmup: '' })
  const set = (key: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [key]: e.target.value })
  const start = parseUtc(form.start), end = parseUtc(form.end)
  const freeze = () => onFreeze({
    family: 'eurusd-h1-sweep-bos', hypothesis: 'Menunggu BOS M15 setelah sweep H1 searah H4 menambah ekuitas bersih dibanding langsung masuk.',
    feed: { source: form.source, rights: form.rights }, window: { start_ms: start, end_ms: end },
    account: { capital: Number(form.capital), units: Number(form.units) }, costs: { slippage_ticks: 1 },
    warmup_segments: form.warmup.split(/[\s,]+/).filter(Boolean),
  })
  const fields: [keyof typeof form, string, string][] = [['source', 'Sumber data', 'text'], ['rights', 'Hak pakai data', 'text'], ['capital', 'Modal per lengan (USD)', 'number'], ['units', 'Unit EUR per order', 'number'], ['start', 'Jendela mulai (UTC)', 'datetime-local'], ['end', 'Jendela akhir (UTC)', 'datetime-local'], ['warmup', 'SHA-256 segmen warmup sebelum freeze', 'text']]
  return (
    <div className="lab-form">
      {fields.map(([key, label, type]) => <label key={key}>{label}<Input size="small" type={type} aria-label={label} value={form[key]} onChange={set(key)} /></label>)}
      <p className="wide">EURUSD, aturan bawaan (20 H1, tunggu BOS 8 bar, keluar 24 bar, 1R), komisi 0, slippage 1 tick. Sesudah dibekukan tidak bisa diubah.</p>
      <Button size="small" variant="primary" disabled={busy || !form.source || !form.rights || !start || !end} onClick={freeze}>Bekukan protokol</Button>
    </div>
  )
}

export function PaperPanel() {
  const [protocols, setProtocols] = useState<PaperProtocol[]>([])
  const [attempts, setAttempts] = useState<PaperAttempt[]>([])
  const [selected, setSelected] = useState('')
  const [events, setEvents] = useState<PaperEvent[]>([])
  const [next, setNext] = useState<number | null>(null)
  const [daily, setDaily] = useState<PaperDaily | null>(null)
  const [checked, setChecked] = useState<{ id: string; result: PaperCheck } | null>(null)
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const attempt = attempts.find((a) => a.attempt_id === selected) ?? null
  // answers of a request that was made for another attempt are never shown
  const current = useRef(selected)
  current.current = selected
  const check = checked?.id === selected ? checked.result : null
  const working = useRef(false)
  const fail = (e: Error) => setError(e.message)

  const reload = useCallback(async () => {
    const [p, a] = await Promise.all([paperApi.protocols(), paperApi.attempts()])
    setProtocols(p); setAttempts(a)
  }, [])
  useEffect(() => { void reload().catch(fail) }, [reload])

  const seq = attempt?.processed_seq
  const sealed = attempt?.sealed === true
  useEffect(() => {
    setEvents([]); setNext(null); setDaily(null); setChecked(null)
    if (!selected || sealed) return
    let live = true
    void Promise.all([paperApi.events(selected, 0), paperApi.daily(selected)]).then(([page, table]) => {
      if (live) { setEvents(page.events); setNext(page.next_after_seq); setDaily(table) }
    }).catch(fail)
    return () => { live = false }
  }, [selected, seq, sealed])

  useEffect(() => { setError(''); setReason('') }, [selected])

  /** one mutation at a time; the view is read again also after a refusal (its seq may be stale) */
  async function act(work: () => Promise<unknown>) {
    if (working.current) return
    working.current = true
    setError(''); setBusy(true)
    try { await work() } catch (e) { fail(e as Error) }
    try { await reload() } catch (e) { setError((shown) => shown || (e as Error).message) }
    working.current = false
    setBusy(false)
  }

  async function more(id: string, after: number) {
    if (working.current) return
    working.current = true
    setBusy(true)
    try {
      const page = await paperApi.events(id, after)
      if (current.current === id) { setEvents((shown) => [...shown, ...page.events]); setNext(page.next_after_seq) }
    } catch (e) { fail(e as Error) }
    working.current = false
    setBusy(false)
  }

  return (
    <div className="lab-panel paper-panel" data-testid="paper">
      <aside>
        <strong className="paper-badge">SIMULASI LOKAL</strong>
        <small>Impor berkas M1 bid/ask. Bukan harga real-time. Tidak ada order ke broker; semua fill buatan lokal.</small>
        <Button size="small" variant="secondary" onClick={() => setSelected('')}>Protokol baru</Button>
        {attempts.map((a) => (
          <Button key={a.attempt_id} size="small" variant={a.attempt_id === selected ? 'primary' : 'tertiary'} onClick={() => setSelected(a.attempt_id)}>{a.attempt_id.slice(0, 8)} · {a.status}</Button>
        ))}
      </aside>
      <div className="lab-main">
        {error && <Callout variant="danger" description={error} />}
        {!attempt && (
          <>
            <h3>Bekukan protokol</h3>
            <FreezeForm busy={busy} onFreeze={(draft) => void act(async () => {
              const made = await paperApi.create((await paperApi.freeze(draft)).protocol_id)
              setSelected(made.attempt_id)
            })} />
          </>
        )}
        {attempt && sealed && <SealedAttempt note={attempt.sealed_note} />}
        {attempt && !sealed && (
          <>
            <h3>{attempt.status} · {MODE[attempt.mode] ?? attempt.mode}</h3>
            {attempt.reason && <Callout variant="danger" description={attempt.reason} />}
            <dl className="paper-facts">
              <dt>Digest protokol</dt><dd data-testid="paper-digest">{attempt.protocol_id}</dd>
              <dt>Sumber</dt><dd>{protocols.find((p) => p.protocol_id === attempt.protocol_id)?.manifest.feed.source} (berkas, tanpa jaringan)</dd>
              <dt>Bar terakhir</dt><dd>{attempt.last_bar ? `${formatTime(attempt.last_bar)} UTC` : 'belum ada'}</dd>
              <dt>Input diproses</dt><dd>{attempt.processed_seq} dari {attempt.last_seq}</dd>
              <dt>Gap terakhir</dt><dd>{attempt.last_gap ? `${attempt.last_gap.minutes} menit sampai ${formatTime(attempt.last_gap.to)} UTC` : 'tidak ada'}</dd>
              {(['control', 'bos'] as const).map((name) => {
                const arm = attempt.arms[name]
                return (
                  <div key={name} className="paper-arm">
                    <dt>{ARM[name]}</dt>
                    <dd>{arm ? `ekuitas ${money(arm.equity)} · ${arm.position ? `${arm.position.side > 0 ? 'long' : 'short'} ${arm.position.units} di ${price(arm.position.price)}, SL ${price(arm.position.sl)}, TP ${price(arm.position.tp)}` : 'tanpa posisi'}` : '–'}</dd>
                  </div>
                )
              })}
            </dl>
            <section>
              <label>Tambah segmen CSV<input type="file" accept=".csv" aria-label="Segmen CSV" disabled={busy}
                onChange={(e) => { const file = e.target.files?.[0]; e.target.value = ''; if (file) void act(() => paperApi.upload(attempt.attempt_id, file)) }} /></label>
              <small>Kolom: time,bid_open,bid_high,bid_low,bid_close,ask_open,ask_high,ask_low,ask_close (UTC, ...Z)</small>
              {attempt.segments.map((s) => <div key={s.no}>Segmen {s.no}: {s.status === 'accepted' ? `diterima, ${s.applied} bar baru` : `dikarantina: ${s.reason}`}</div>)}
            </section>
            <section className="paper-commands">
              <Input size="small" aria-label="Alasan perintah" placeholder="Alasan" value={reason} onChange={(e) => setReason(e.target.value)} />
              {([['pause', 'Pause'], ['resume', 'Resume'], ['stop', 'Stop'], ['seal', 'Segel (tanpa fill)']] as const).map(([name, label]) => (
                <Button key={name} size="small" variant="secondary" disabled={busy || !reason.trim() || attempt.status === 'SEALED'}
                  onClick={() => void act(() => paperApi.command(attempt.attempt_id, name, reason, attempt.last_seq).then(() => setReason('')))}>{label}</Button>
              ))}
            </section>
            <section>
              <h4>Dua pertanyaan terpisah</h4>
              <Button size="small" variant="secondary" disabled={busy} onClick={() => void act(() => paperApi.check(attempt.attempt_id).then((result) => setChecked({ id: attempt.attempt_id, result })))}>Periksa replay</Button>
              <p data-testid="paper-replay">Replay konsisten: {check ? (check.consistent && check.invariants_ok ? `ya (${check.matched} input)` : 'TIDAK') : 'belum diperiksa'}</p>
              <p data-testid="paper-evidence">Bukti prospektif cukup: tidak (mode deskriptif)</p>
              {check?.first_difference && <Callout variant="danger" description={`Beda pertama di seq ${check.first_difference.seq}, ordinal ${check.first_difference.ordinal ?? '–'} (${check.first_difference.class}): tersimpan ${JSON.stringify(check.first_difference.expected)}, replay ${JSON.stringify(check.first_difference.actual)}`} />}
            </section>
            <section>
              <h4>Timeline</h4>
              <ul className="paper-timeline" data-testid="paper-timeline">
                {events.map((e) => <li key={`${e.seq}-${e.ordinal}`}>{eventTime(e) ? formatTime(eventTime(e)!) : ''} {describe(e)}</li>)}
              </ul>
              {next !== null && <Button size="small" variant="tertiary" disabled={busy} onClick={() => void more(attempt.attempt_id, next)}>Muat berikutnya</Button>}
            </section>
            {daily && (
              <section>
                <h4>D harian berpasangan (bp, B − C)</h4>
                <p>{daily.summary.valid_days} hari valid, {daily.summary.gap_days} gap, {daily.summary.missing_days} hilang; rerata {daily.summary.mean_d_bp === null ? '–' : formatNumber(daily.summary.mean_d_bp)}. {daily.summary.note}</p>
                <Table>
                  <TableHeader><TableRow><TableHead>Sesi</TableHead><TableHead>Mutu</TableHead><TableHead>Net C</TableHead><TableHead>Net B</TableHead><TableHead>D</TableHead></TableRow></TableHeader>
                  <TableBody>
                    {daily.days.map((d) => (
                      <TableRow key={d.date}><TableCell>{d.date}</TableCell><TableCell>{d.quality}</TableCell><TableCell>{d.control ? money(d.control.net) : '–'}</TableCell><TableCell>{d.bos ? money(d.bos.net) : '–'}</TableCell><TableCell>{d.d_bp === null ? '–' : formatNumber(d.d_bp)}</TableCell></TableRow>
                    ))}
                  </TableBody>
                </Table>
              </section>
            )}
          </>
        )}
      </div>
    </div>
  )
}
