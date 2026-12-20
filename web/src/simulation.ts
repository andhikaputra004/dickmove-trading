import type { Run, Trade } from './api'

export interface Snapshot {
  balance: number
  equity: number
  closed: number
  winRate: number | null
  position: Trade | null
  /** unrealized result of the open position */
  floating: number
}

/** What a run looked like at `cursor`, given the price of the candle there. Nothing later may leak in. */
export function snapshot(run: Run, cursor: number, price: number): Snapshot {
  const { capital, contract_size, spread } = run.config
  const done = run.trades.filter((t) => t.exit_time <= cursor)
  const balance = done.reduce((total, t) => total + t.pnl, capital)
  const active = run.trades.find((t) => t.entry_time <= cursor && cursor < t.exit_time)
  // a copy per step: mutating it must never reach the run or another cursor's snapshot
  const position: Trade | null = active ? { ...active, stops: active.stops?.map((s) => [...s] as [number, number]) } : null
  let floating = 0
  if (position) {
    const long = position.side === 'long'
    // same as the engine: prices are bid, a short is bought back at the ask
    floating = ((long ? price : price + spread) - position.entry_price) * (long ? 1 : -1) * position.lots * contract_size
  }
  const winRate = done.length ? (100 * done.filter((t) => t.pnl > 0).length) / done.length : null
  return { balance, equity: balance + floating, closed: done.length, winRate, position, floating }
}

/** The first entry or exit after `cursor`. */
export function nextEvent(run: Run, cursor: number): number | null {
  const later = run.trades.flatMap((t) => [t.entry_time, t.exit_time]).filter((time) => time > cursor)
  return later.length ? later.reduce((a, b) => Math.min(a, b)) : null
}

/** The stop a trade had at `cursor`: moves count from the moment they were made. */
export function stopAt(trade: Trade, cursor: number): number | null {
  if (trade.initial_sl === undefined) return trade.sl
  let stop = trade.initial_sl
  for (const [time, value] of trade.stops ?? []) if (time <= cursor) stop = value
  return stop
}
