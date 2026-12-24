import { useState } from 'react'
import { api, type Dataset, type Mapping } from './api'
import { formatTime } from './format'
import { Button, Callout, CheckBoxItem, Input, Modal, Dropdown, Table, TableBody, TableCell, TableRow } from './ui'

const FIELDS = ['time', 'open', 'high', 'low', 'close', 'volume'] as const
const ZONES = [
  ['UTC', 'UTC'], ['NY+7', 'Server MetaTrader (New York +7, GMT+2/+3)'], ['Asia/Jakarta', 'WIB (Asia/Jakarta)'],
  ['America/New_York', 'New York'], ['Europe/London', 'London'], ['Etc/GMT-2', 'GMT+2 tetap'],
]

export function ImportReport({ done }: { done: Dataset }) {
  return (
    <div className="report">
      <p><b>{done.rows.toLocaleString()}</b> bar {done.symbol}: {formatTime(done.start)} – {formatTime(done.end)} UTC.</p>
      <ul>
        <li>Resolusi dasar {done.base_seconds / 60} menit, padat sejak {formatTime(done.report.dense_from)}.</li>
        <li>Duplikat {done.report.duplicates}, urutan salah {done.report.out_of_order}, OHLC tidak masuk akal (dibuang) {done.report.invalid_ohlc}.</li>
        <li>Gap {done.report.gaps.toLocaleString()} (termasuk akhir pekan).{' '}
          {done.report.largest_gaps.slice(0, 3).map((g) => `${formatTime(g.from)} → ${formatTime(g.to)}`).join('; ')}</li>
        {done.report.market_gaps && (
          <li>Terjadwal (akhir pekan/rollover) {done.report.market_gaps.scheduled.count.toLocaleString()}; feed mati ≥60 menit {done.report.market_gaps.outages.count.toLocaleString()}
            {' '}({done.report.market_gaps.outages.minutes.toLocaleString()} menit); lubang kecil {done.report.market_gaps.minor.count.toLocaleString()}.</li>
        )}
      </ul>
      {!!done.report.anomalies?.length && (
        <Callout variant="warning" description={
          <>
            {done.report.anomalies.slice(0, 5).map((a, i) => <div key={i}>{a.time ? `${formatTime(a.time)} UTC: ` : ''}{a.message}</div>)}
            {(done.report.bad_ticks ?? 0) > 5 && <div>…total bad tick: {done.report.bad_ticks}. Data tidak diubah.</div>}
          </>
        } />
      )}
      {done.report.anomalies_sealed && <p>Anomali harga pada periode tersegel disembunyikan.</p>}
    </div>
  )
}

export function ImportDialog({ datasets, onClose, onChanged }: { datasets: Dataset[]; onClose: () => void; onChanged: (imported?: Dataset) => void }) {
  const [file, setFile] = useState<File | null>(null)
  const [symbol, setSymbol] = useState('')
  const [timezone, setTimezone] = useState('UTC')
  const [mapping, setMapping] = useState<Mapping | null>(null)
  const [rows, setRows] = useState<string[][]>([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState<Dataset | null>(null)

  async function pick(next: File | null) {
    setFile(next); setMapping(null); setRows([]); setError(''); setDone(null)
    if (!next) return
    setSymbol(next.name.replace(/\.[^.]*$/, '').replace(/\d+$/, '').toUpperCase())
    try {
      const preview = await api.preview(next)
      setMapping(preview.mapping); setRows(preview.rows)
    } catch (e) { setError((e as Error).message) }
  }

  async function submit() {
    if (!file || !mapping) return
    setBusy(true); setError('')
    try {
      const dataset = await api.importCsv(file, symbol, timezone, mapping)
      setDone(dataset)
      onChanged(dataset)
    } catch (e) { setError((e as Error).message) }
    setBusy(false)
  }

  async function remove(dataset: Dataset) {
    if (!window.confirm(`Hapus dataset ${dataset.symbol} (${dataset.rows.toLocaleString()} bar)?`)) return
    try { await api.deleteDataset(dataset.id); onChanged() } catch (e) { setError((e as Error).message) }
  }

  const column = (field: string) => {
    const value = mapping?.columns[field]
    return Array.isArray(value) ? value.join('+') : value ?? ''
  }

  function setColumn(field: string, text: string) {
    const parts = text.split('+').filter((p) => p !== '').map(Number)
    setMapping({ ...mapping!, columns: { ...mapping!.columns, [field]: !parts.length ? null : field === 'time' ? parts : parts[0] } })
  }

  const columns = rows[0]?.length ?? 0

  return (
    <Modal title="Data" open onOpenChange={(open) => !open && onClose()} size="lg">
      <div className="dialog">
        <div className="fields">
          <label>File CSV<input type="file" accept=".csv,.txt" onChange={(e) => pick(e.target.files?.[0] ?? null)} /></label>
          <label>Simbol<Input size="small" value={symbol} onChange={(e) => setSymbol(e.target.value)} /></label>
          <span>Zona waktu sumber
            <Dropdown label="Zona waktu sumber" value={timezone} options={ZONES.map(([value, label]) => ({ value, label }))} onChange={setTimezone} />
          </span>
        </div>
        {mapping && (
          <>
            <div className="fields">
              {FIELDS.map((field) => (
                <span key={field}>{field}
                  <Dropdown label={field} value={String(column(field)) || '-'} onChange={(v) => setColumn(field, v === '-' ? '' : v)} options={[
                    { value: '-', label: field === 'volume' ? '(tidak ada)' : '(pilih)' },
                    ...Array.from({ length: columns }, (_, i) => ({ value: String(i), label: `kolom ${i + 1}` })),
                    ...(field === 'time' && columns > 1 ? [{ value: '0+1', label: 'kolom 1 + 2' }] : []),
                  ]} />
                </span>
              ))}
              <CheckBoxItem label="Ada baris judul" checked={mapping.has_header} onChange={(on) => setMapping({ ...mapping, has_header: on })} />
              <label>Format waktu<Input size="small" placeholder="otomatis, mis. %d/%m/%Y %H:%M" value={mapping.datetime_format ?? ''} onChange={(e) => setMapping({ ...mapping, datetime_format: e.target.value || null })} /></label>
            </div>
            <Table className="preview"><TableBody>{rows.slice(0, 6).map((row, i) => <TableRow key={i}>{row.map((cell, j) => <TableCell key={j}>{cell}</TableCell>)}</TableRow>)}</TableBody></Table>
            <Button variant="primary" disabled={busy || !symbol.trim()} onClick={submit}>{busy ? 'Mengimpor…' : 'Impor'}</Button>
          </>
        )}
        {error && <Callout variant="danger" description={error} />}
        {done && <ImportReport done={done} />}
        <h3>Dataset tersimpan</h3>
        {!datasets.length && <p>Belum ada.</p>}
        <ul className="datasets">
          {datasets.map((d) => (
            <li key={d.id}><span>{d.symbol} · {d.rows.toLocaleString()} bar · {formatTime(d.start)} – {formatTime(d.end)}</span><Button size="small" variant="secondary" buttonType="destructive" onClick={() => remove(d)}>Hapus</Button></li>
          ))}
        </ul>
        <Button variant="secondary" onClick={onClose}>Tutup</Button>
      </div>
    </Modal>
  )
}
