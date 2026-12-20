import { api } from './api'

const FILES: [Parameters<typeof api.exportUrl>[1], string][] = [
  ['trades.csv', 'Unduh trade (CSV)'], ['equity.csv', 'Unduh ekuitas (CSV)'], ['export.json', 'Unduh hasil lengkap (JSON)'], ['report.html', 'Unduh laporan (HTML)'],
]

/** Full per-run exports: every trade (no row cap), the equity curve, the whole run and a one-file report. */
export function ExportLinks({ runId }: { runId: string }) {
  return (
    <p className="exports" aria-label="Ekspor run">
      {FILES.map(([file, label]) => <a key={file} className="download" href={api.exportUrl(runId, file)} download>{label}</a>)}
    </p>
  )
}
