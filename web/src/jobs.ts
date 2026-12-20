import { useEffect, useRef, useState } from 'react'
import { api, type Job, type JobKind } from './api'

/** How often a running job is asked for its progress (tests shorten it). */
export const poll = { ms: 400 }
export const CANCELLED = Symbol('cancelled')

/**
 * Start a background job and wait for it. Resolves with the result, `CANCELLED` when the user cancelled it, and throws
 * the server's message when the job failed. `onJob` sees every status/progress update, `shouldCancel` is asked each poll.
 */
export async function runJob<T>(kind: JobKind, body: object, onJob: (job: Job) => void, shouldCancel: () => boolean = () => false): Promise<T | typeof CANCELLED> {
  let job = await api.createJob(kind, body)
  onJob(job)
  let asked = false
  for (;;) {
    if (job.status === 'succeeded') return api.jobResult<T>(job.id)
    if (job.status === 'cancelled') return CANCELLED
    if (job.status === 'failed') throw new Error(job.error?.message ?? 'Job gagal.')
    if (!asked && shouldCancel()) { asked = true; job = await api.cancelJob(job.id); onJob(job); continue }
    await new Promise((resolve) => setTimeout(resolve, poll.ms))
    job = await api.job(job.id)
    onJob(job)
  }
}

/** State for one background job at a time: `run` resolves with the result (null when cancelled), `cancel` asks the server to stop. */
export function useJob() {
  const [job, setJob] = useState<Job | null>(null)
  const wanted = useRef(false)
  const alive = useRef(true)
  useEffect(() => { alive.current = true; return () => { alive.current = false } }, [])

  async function run<T>(kind: JobKind, body: object): Promise<T | null> {
    wanted.current = false
    try {
      const result = await runJob<T>(kind, body, (j) => alive.current && setJob(j), () => wanted.current)
      return result === CANCELLED ? null : result
    } finally { if (alive.current) setJob(null) }
  }
  return { job, run, cancel: () => { wanted.current = true } }
}
