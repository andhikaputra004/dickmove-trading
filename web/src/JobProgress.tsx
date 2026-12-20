import type { Job } from './api'
import { Button } from './ui'

/** Progress of a running background job with a cancel button. */
export function JobProgress({ job, label, onCancel }: { job: Job | null; label: string; onCancel: () => void }) {
  const { done, total } = job?.progress ?? { done: 0, total: 0 }
  const stopping = !!job?.cancel_requested
  return (
    <div className="job-progress" role="status">
      <span>{label}{job?.status === 'queued' ? ' (antre)' : ''}: {done}/{total || '…'}{stopping ? ' · membatalkan…' : ''}</span>
      <progress aria-label={`Progres ${label}`} max={total || 1} value={total ? done : undefined} />
      <Button size="extra-small" variant="secondary" disabled={stopping} onClick={onCancel}>Batalkan</Button>
    </div>
  )
}
