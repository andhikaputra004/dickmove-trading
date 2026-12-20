import { describe, expect, it } from 'vitest'
import type { Run } from '../src/api'
import { fanGeometry, overlaySeries, regimeGeometry } from '../src/charts'

const paths = { p5: [10, 8, 6], p25: [10, 9, 8], p50: [10, 10, 10], p75: [10, 11, 12], p95: [10, 12, 14] }
const run = (id: string, capital: number, equity: number[], t0 = 0): Run =>
  ({ id, config: { capital }, equity: equity.map((e, i) => ({ timestamp: t0 + i * 1000, equity: e, drawdown: 0 })) }) as unknown as Run

describe('fanGeometry', () => {
  it('closes the p5-p95 band over its own bounds and keeps the median inside it', () => {
    const fan = fanGeometry(paths)!
    expect([fan.low, fan.high]).toEqual([6, 14])
    expect(fan.outer.split(' ')).toHaveLength(6) // 3 points out, 3 back
    expect(fan.median.split(' ')).toHaveLength(3)
  })
  it('has nothing to draw without paths', () => {
    expect(fanGeometry({ p5: [], p25: [], p50: [], p75: [], p95: [] })).toBeNull()
  })
})

describe('overlaySeries', () => {
  it('indexes every run to 100 at its own capital, on a shared time axis', () => {
    const o = overlaySeries([run('a', 1000, [1000, 1100]), run('b', 10, [10, 9], 500)])!
    expect(o.low).toBeCloseTo(90); expect(o.high).toBeCloseTo(110)
    expect(o.lines.map((l) => l.id)).toEqual(['a', 'b'])
    expect(o.lines[0].color).not.toBe(o.lines[1].color)
    expect([o.from, o.to]).toEqual([0, 1500])
  })
  it('is null for runs without equity', () => {
    expect(overlaySeries([run('a', 1, [])])).toBeNull()
  })
})

describe('regimeGeometry', () => {
  const point = (score: number | null, crowded: boolean) => ({ time: 0, score, edge_density: null, mean_correlation: null, crowded })
  it('turns crowded stretches into rectangles and skips warm-up scores', () => {
    const g = regimeGeometry([point(null, false), point(0.7, true), point(0.8, true), point(0.3, false), point(0.7, true)], 0.65, 0.45)!
    expect(g.spans).toHaveLength(2)
    expect(g.line.split(' ')).toHaveLength(4)
    expect(g.enterY).toBeLessThan(g.exitY) // a higher threshold sits higher on the chart
  })
})
