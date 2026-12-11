import { describe, expect, it } from 'vitest'
import { describeMeasure, riskReward } from '../src/measure'

describe('long and short position', () => {
  it('gives reward divided by risk', () => {
    expect(riskReward('long', 100, 95, 115)).toEqual({ risk: 5, reward: 15, ratio: 3 })
    expect(riskReward('short', 100, 102, 96)).toEqual({ risk: 2, reward: 4, ratio: 2 })
  })

  it('rejects a stop or target on the wrong side', () => {
    expect(riskReward('long', 100, 105, 115)).toBeNull()
    expect(riskReward('short', 100, 102, 104)).toBeNull()
  })
})

describe('measure', () => {
  it('shows price change, percent, bars and duration', () => {
    const text = describeMeasure({ value: 100, dataIndex: 3, timestamp: 0 }, { value: 110, dataIndex: 15, timestamp: 3 * 3600_000 + 60_000 }, 2)
    expect(text).toBe('+10.00 (+10.00%) · 12 bar · 3j 1m')
  })
})

import { effectiveMagnet } from '../src/drawings'

describe('temporary magnet', () => {
  it('forces a strong magnet while the modifier is held', () => {
    expect(effectiveMagnet('normal', true)).toBe('strong_magnet')
    expect(effectiveMagnet('weak_magnet', true)).toBe('strong_magnet')
  })
  it('uses the toolbar choice otherwise', () => {
    expect(effectiveMagnet('normal', false)).toBe('normal')
    expect(effectiveMagnet('weak_magnet', false)).toBe('weak_magnet')
  })
})
