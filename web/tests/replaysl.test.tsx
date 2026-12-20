import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { api, type ReplayCase, type ReplaySl, type ReplayStatus } from '../src/api'
import { DEFAULT_N, ReplaySlPanel, ReplaySlView, STATUS_TEXT } from '../src/ReplaySlPanel'

const kase = (id: number, status: ReplayStatus, extra: Partial<ReplayCase> = {}): ReplayCase => ({
  trade_id: id, side: 'long', exit_time: id, status, truncated: false, window_minutes: 5, target_r: 2, minutes_to_target: status === 'hit' ? 3 : null,
  max_favorable_r: 1.5, max_adverse_r: 0.5, final_move_r: 0.2, ...extra,
})
const report = (cases: ReplayCase[]): ReplaySl => {
  const by = { hit: 0, miss: 0, truncated: 0, no_target: 0, ambiguous_order: 0, no_risk: 0 } as Record<ReplayStatus, number>
  cases.forEach((c) => { by[c.status] += 1 })
  const evaluable = by.hit + by.miss
  return { version: 1, run_id: 'r', n: 20, timeframe: 'M15', include_trail: false, cases, definitions: {},
    summary: { cases: cases.length, by_status: by, evaluable, hit_rate: evaluable ? (100 * by.hit) / evaluable : null, median_minutes_to_target: 3, p25_minutes_to_target: 3, p75_minutes_to_target: 3, avg_max_favorable_r: 1.5, small_sample: evaluable < 10 } }
}

describe('ReplaySlView', () => {
  const html = renderToStaticMarkup(<ReplaySlView report={report([kase(1, 'hit'), kase(2, 'miss'), kase(3, 'truncated'), kase(4, 'no_target'), kase(5, 'ambiguous_order'), kase(6, 'hit', { truncated: true })])} runId="abc" />)
  it('counts every category on its own', () => {
    expect(html).toMatch(/data-testid="replay-hit"[^>]*>2</)
    for (const k of ['miss', 'truncated', 'no_target', 'ambiguous_order', 'no_risk'] as ReplayStatus[]) expect(html).toContain(`replay-${k}`)
    for (const text of Object.values(STATUS_TEXT)) expect(html).toContain(text)
  })
  it('says how many cases could be judged and marks small samples', () => {
    expect(html).toContain('6 trade kena SL')
    expect(html).toContain('3 bisa dinilai')
    expect(html).toContain('sampel kecil')
    expect(html).toContain('jendela terpotong')
  })
  it('links the CSV with the same N', () => expect(html).toContain('/api/runs/abc/replay-sl.csv?n=20'))
  it('explains a run without stops', () => expect(renderToStaticMarkup(<ReplaySlView report={report([])} />)).toContain('Tidak ada trade yang berakhir di SL'))
})

describe('ReplaySlPanel', () => {
  it('starts with the default N and a Replay button, nothing computed yet', () => {
    const html = renderToStaticMarkup(<ReplaySlPanel runId="abc" />)
    expect(DEFAULT_N).toBe(20)
    expect(html).toContain('value="20"')
    expect(html).toContain('Replay')
    expect(html).not.toContain('data-testid="replay-sl"')
    expect(api.replaySlCsvUrl('abc', 5)).toBe('/api/runs/abc/replay-sl.csv?n=5')
  })
})
