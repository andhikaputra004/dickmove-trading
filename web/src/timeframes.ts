/** Shared timeframe codes and helpers (kept free of chart library imports so SSR/unit tests stay light). */
export const TIMEFRAME_CODES = ['M1', 'M5', 'M15', 'M30', 'H1', 'H4', 'D1', 'W1'] as const
export type TimeframeCode = (typeof TIMEFRAME_CODES)[number]

export const TIMEFRAME_SECONDS: Record<TimeframeCode, number> = {
  M1: 60, M5: 300, M15: 900, M30: 1800, H1: 3600, H4: 14400, D1: 86400, W1: 604800,
}

export const MTF_TIMEFRAMES: readonly TimeframeCode[] = ['M5', 'M15', 'M30', 'H1', 'H4', 'D1', 'W1']
export const MTF_DEFAULT: readonly TimeframeCode[] = ['M15', 'H1', 'H4']

export const MTF_PRESETS: readonly { label: string; timeframes: readonly TimeframeCode[] }[] = [
  { label: 'Intraday', timeframes: ['M5', 'M15', 'M30', 'H1'] },
  { label: 'Swing', timeframes: ['H1', 'H4', 'D1'] },
  { label: 'Semua', timeframes: MTF_TIMEFRAMES },
]

const TF_PARAM_NAMES = new Set(['htf', 'higher_timeframe'])

export function isTimeframeCode(value: unknown): value is TimeframeCode {
  return typeof value === 'string' && (TIMEFRAME_CODES as readonly string[]).includes(value)
}

/** True when a strategy parameter represents a timeframe and should be edited with a dropdown. */
export function isTimeframeParam(key: string, value: unknown): boolean {
  return typeof value === 'string' && (TF_PARAM_NAMES.has(key.toLowerCase()) || isTimeframeCode(value))
}

/** Deduplicate and order valid timeframe codes from lowest to highest duration. */
export function sortTimeframes(values: Iterable<string>): TimeframeCode[] {
  const seen = new Set<TimeframeCode>()
  for (const value of values) {
    if (isTimeframeCode(value)) seen.add(value)
  }
  return TIMEFRAME_CODES.filter((code) => seen.has(code))
}
