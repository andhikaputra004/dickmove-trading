import type { Run } from './api'
import { formatNumber } from './format'
import { snapshot, stopAt } from './simulation'

const price5 = (value: number) => String(Number(value.toFixed(5)))

/** Account state of a backtest at the replay position. */
export function SimulationBar({ run, cursor, price }: { run: Run; cursor: number; price: number | null }) {
  // without the price of this moment the floating result is unknown
  const now = snapshot(run, cursor, price ?? 0)
  const position = now.position
  const stop = position && stopAt(position, cursor)
  const floating = position && price === null ? null : now.floating
  const signed = (value: number | null) => `${value !== null && value > 0 ? '+' : ''}${formatNumber(value)}`
  const stats: [string, string][] = [
    ['Saldo', formatNumber(now.balance)],
    ['Equity', formatNumber(floating === null ? null : now.equity)],
    ['Trade selesai', String(now.closed)],
    ['Win rate', now.winRate === null ? '–' : `${formatNumber(now.winRate, 1)}%`],
  ]
  return (
    <div className="simulation" aria-label="Simulasi">
      <b>{run.strategy}</b>
      {stats.map(([label, value]) => <span key={label}><small>{label}</small> <b data-testid={`sim-${label}`}>{value}</b></span>)}
      <span data-testid="sim-position">
        {position ? (
          <>
            {position.side.toUpperCase()} {position.lots} @ {price5(position.entry_price)}
            {stop != null && ` · SL ${price5(stop)}`}{position.tp !== null && ` · TP ${price5(position.tp)}`}
            {' '}<b className={floating !== null && floating < 0 ? 'loss' : 'win'}>{signed(floating)}</b>
          </>
        ) : 'Tidak ada posisi'}
      </span>
    </div>
  )
}
