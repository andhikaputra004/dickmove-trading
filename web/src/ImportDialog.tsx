import { useState } from 'react'
import { api, type Dataset, type Mapping } from './api'
import { formatTime } from './format'

const FIELDS = ['time', 'open', 'high', 'low', 'close', 'volume'] as const
const ZONES = [
  ['UTC', 'UTC'], ['NY+7', 'Server MetaTrader (New York +7, GMT+2/+3)'], ['Asia/Jakarta', 'WIB (Asia/Jakarta)'],
  ['America/New_York', 'New York'], ['Europe/London', 'London'], ['Etc/GMT-2', 'GMT+2 tetap'],
]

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
    <div className="modal" role="dialog" aria-label="Data">
      <div className="dialog">
        <header><h2>Data</h2><button onClick={onClose}>Tutup</button></header>
        <div className="fields">
          <label>File CSV<input type="file" accept=".csv,.txt" onChange={(e) => pick(e.target.files?.[0] ?? null)} /></label>
          <label>Simbol<input value={symbol} onChange={(e) => setSymbol(e.target.value)} /></label>
          <label>Zona waktu sumber
            <select value={timezone} onChange={(e) => setTimezone(e.target.value)}>
              {ZONES.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
            </select>
          </label>
        </div>
        {mapping && (
          <>
            <div className="fields">
              {FIELDS.map((field) => (
                <label key={field}>{field}
                  <select value={column(field)} onChange={(e) => setColumn(field, e.target.value)}>
                    <option value="">{field === 'volume' ? '(tidak ada)' : '(pilih)'}</option>
                    {Array.from({ length: columns }, (_, i) => <option key={i} value={i}>kolom {i + 1}</option>)}
                    {field === 'time' && columns > 1 && <option value="0+1">kolom 1 + 2</option>}
                  </select>
                </label>
              ))}
              <label>Ada baris judul<input type="checkbox" checked={mapping.has_header} onChange={(e) => setMapping({ ...mapping, has_header: e.target.checked })} /></label>
              <label>Format waktu<input placeholder="otomatis, mis. %d/%m/%Y %H:%M" value={mapping.datetime_format ?? ''} onChange={(e) => setMapping({ ...mapping, datetime_format: e.target.value || null })} /></label>
            </div>
            <table className="preview"><tbody>{rows.slice(0, 6).map((row, i) => <tr key={i}>{row.map((cell, j) => <td key={j}>{cell}</td>)}</tr>)}</tbody></table>
            <button className="primary" disabled={busy || !symbol.trim()} onClick={submit}>{busy ? 'Mengimpor…' : 'Impor'}</button>
          </>
        )}
        {error && <p className="error">{error}</p>}
        {done && (
          <div className="report">
            <p><b>{done.rows.toLocaleString()}</b> bar {done.symbol}: {formatTime(done.start)} – {formatTime(done.end)} UTC.</p>
            <ul>
              <li>Resolusi dasar {done.base_seconds / 60} menit, padat sejak {formatTime(done.report.dense_from)}.</li>
              <li>Duplikat {done.report.duplicates}, urutan salah {done.report.out_of_order}, OHLC tidak masuk akal (dibuang) {done.report.invalid_ohlc}.</li>
              <li>Gap {done.report.gaps.toLocaleString()} (termasuk akhir pekan).{' '}
                {done.report.largest_gaps.slice(0, 3).map((g) => `${formatTime(g.from)} → ${formatTime(g.to)}`).join('; ')}</li>
            </ul>
          </div>
        )}
        <h3>Dataset tersimpan</h3>
        {!datasets.length && <p>Belum ada.</p>}
        <ul className="datasets">
          {datasets.map((d) => (
            <li key={d.id}><span>{d.symbol} · {d.rows.toLocaleString()} bar · {formatTime(d.start)} – {formatTime(d.end)}</span><button onClick={() => remove(d)}>Hapus</button></li>
          ))}
        </ul>
      </div>
    </div>
  )
}
