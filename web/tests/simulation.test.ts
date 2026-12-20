import { describe, expect, it } from 'vitest'
import type { Run, Trade } from '../src/api'
import { nextEvent, snapshot, stopAt } from '../src/simulation'

const trade = (change: Partial<Trade>): Trade => ({
  side: 'long', lots: 2, entry_time: 100, entry_price: 10, exit_time: 200, exit_price: 13, sl: 9, tp: null, reason: 'signal', pnl: 60, ...change,
})
const run = (...trades: Trade[]) => ({ trades, config: { capital: 1000, contract_size: 10, spread: 0.5 } }) as unknown as Run

describe('simulation snapshot', () => {
  const two = run(trade({}), trade({ side: 'short', entry_time: 200, entry_price: 13, exit_time: 300, exit_price: 14, pnl: -20 }))

  it('shows only the capital before the first entry', () => {
    expect(snapshot(two, 99, 10)).toEqual({ balance: 1000, equity: 1000, closed: 0, winRate: null, position: null, floating: 0 })
  })

  it('shows the open position without its result', () => {
    const now = snapshot(two, 150, 11)
    expect([now.balance, now.floating, now.equity, now.closed, now.position?.side]).toEqual([1000, 20, 1020, 0, 'long'])
  })

  it('books a trade at its exit and prices a short at the ask', () => {
    const now = snapshot(two, 200, 12)
    expect([now.balance, now.closed, now.winRate, now.position?.side, now.floating]).toEqual([1060, 1, 100, 'short', 10])
  })

  it('ends at the capital plus every result', () => {
    const now = snapshot(two, 300, 14)
    expect([now.balance, now.equity, now.closed, now.winRate, now.position]).toEqual([1040, 1040, 2, 50, null])
  })

  it('finds the next entry or exit', () => {
    expect([nextEvent(two, 0), nextEvent(two, 100), nextEvent(two, 200), nextEvent(two, 300)]).toEqual([100, 200, 300, null])
  })
})

describe('stop at a moment of the replay', () => {
  const trailed = trade({ sl: 12, initial_sl: 9, stops: [[150, 10], [180, 12]] })

  it('starts at the first stop and moves only once a move has happened', () => {
    expect([stopAt(trailed, 100), stopAt(trailed, 149), stopAt(trailed, 150), stopAt(trailed, 179), stopAt(trailed, 199)]).toEqual([9, 9, 10, 10, 12])
  })

  it('uses the stored stop for runs made before stops were recorded', () => {
    expect(stopAt(trade({ sl: 9 }), 150)).toBe(9)
  })
})

describe('snapshot isolation (audit F13)', () => {
  it('hands out a copy of the open position so a mutation cannot reach another cursor', () => {
    const open = run(trade({}))
    const first = snapshot(open, 150, 11)
    first.position!.pnl = -20
    first.position!.stops = [[1, 2]]
    const second = snapshot(open, 160, 12)
    expect(second.position).not.toBe(first.position)
    expect(second.position?.pnl).toBe(60)
    expect(open.trades[0].pnl).toBe(60)
    expect(open.trades[0].stops).toBeUndefined()
  })

  it('gives identical snapshots for the same prefix', () => {
    const open = run(trade({}))
    snapshot(open, 150, 11).position!.pnl = 999
    expect(snapshot(open, 150, 11)).toEqual(snapshot(open, 150, 11))
    expect(snapshot(open, 150, 11).position?.pnl).toBe(60)
  })
})
