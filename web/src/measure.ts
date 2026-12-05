export function riskReward(side: 'long' | 'short', entry: number, stop: number, target: number) {
  const sign = side === 'long' ? 1 : -1
  const risk = (entry - stop) * sign
  const reward = (target - entry) * sign
  return risk > 0 && reward > 0 ? { risk, reward, ratio: reward / risk } : null
}

export function duration(ms: number) {
  const minutes = Math.round(Math.abs(ms) / 60_000)
  const parts = [[Math.floor(minutes / 1440), 'h'], [Math.floor(minutes / 60) % 24, 'j'], [minutes % 60, 'm']] as const
  return parts.filter(([amount]) => amount).map(([amount, unit]) => `${amount}${unit}`).join(' ') || '0m'
}

interface MeasurePoint { value: number; dataIndex: number; timestamp: number }

export function describeMeasure(from: MeasurePoint, to: MeasurePoint, precision: number) {
  const change = to.value - from.value
  const sign = change >= 0 ? '+' : ''
  const percent = from.value ? (change / from.value) * 100 : 0
  return `${sign}${change.toFixed(precision)} (${sign}${percent.toFixed(2)}%) · ${to.dataIndex - from.dataIndex} bar · ${duration(to.timestamp - from.timestamp)}`
}
