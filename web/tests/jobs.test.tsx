import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Job } from '../src/api'
import { JobProgress } from '../src/JobProgress'
import { CANCELLED, poll, runJob } from '../src/jobs'

const job = (status: Job['status'], done = 0, extra: Partial<Job> = {}): Job => ({
  id: 'j1', kind: 'sweep', status, progress: { done, total: 4, message: '' }, cancel_requested: false, error: null, ...extra,
})

/** A fake server: each GET /jobs/j1 answers the next queued job; calls are recorded. */
function server(states: Job[], result: unknown = { ok: true }) {
  const calls: string[] = []
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    calls.push(`${method} ${url}`)
    const answer = (body: unknown, ok = true) => ({ ok, status: ok ? 200 : 409, json: async () => body })
    if (url.endsWith('/jobs/j1/result')) return answer(result)
    if (url.endsWith('/jobs/j1/cancel')) return answer(job('running', 1, { cancel_requested: true }))
    return answer(states.length > 1 ? states.shift() : states[0])
  }))
  return calls
}

beforeEach(() => { poll.ms = 1 })
afterEach(() => vi.unstubAllGlobals())

describe('runJob', () => {
  it('reports progress while polling and resolves with the result', async () => {
    server([job('queued'), job('running', 1), job('running', 3), job('succeeded', 4)], { cells: 4 })
    const seen: number[] = []
    const result = await runJob('sweep', {}, (j) => seen.push(j.progress.done))
    expect(result).toEqual({ cells: 4 })
    expect(seen).toEqual([0, 1, 3, 4])
  })

  it('throws the message of a failed job', async () => {
    server([job('running'), job('failed', 1, { error: { status: 400, message: 'Script berhenti tanpa hasil' } })])
    await expect(runJob('backtest', {}, () => {})).rejects.toThrow('Script berhenti tanpa hasil')
  })

  it('asks the server to cancel once and resolves CANCELLED when the job ends cancelled', async () => {
    const calls = server([job('running', 1), job('running', 1), job('cancelled', 1)])
    let asked = false
    const result = await runJob('sweep', {}, () => { asked = true }, () => asked)
    expect(result).toBe(CANCELLED)
    expect(calls.filter((c) => c.includes('/cancel'))).toHaveLength(1)
  })
})

describe('JobProgress', () => {
  it('shows done/total, a progress bar and an enabled cancel button', () => {
    const html = renderToStaticMarkup(<JobProgress job={job('running', 2)} label="Sweep" onCancel={() => {}} />)
    expect(html).toContain('Sweep: 2/4')
    expect(html).toContain('<progress')
    expect(html).toContain('Batalkan')
    expect(html).not.toContain('disabled')
  })
  it('disables cancel while the cancel is on its way', () => {
    const html = renderToStaticMarkup(<JobProgress job={job('running', 2, { cancel_requested: true })} label="Sweep" onCancel={() => {}} />)
    expect(html).toContain('membatalkan')
    expect(html).toContain('disabled')
  })
})
