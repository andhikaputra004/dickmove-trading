import type { Drawing } from './drawings'
import type { StepResult } from './replay'

export type Candle = { timestamp: number; open: number; high: number; low: number; close: number; volume: number }
export interface Report {
  duplicates: number; out_of_order: number; invalid_ohlc: number; gaps: number; base_seconds: number; dense_from: number
  largest_gaps: { from: number; to: number; missing: number }[]
  /** absent in datasets imported before the quality checks */
  market_gaps?: {
    scheduled: { count: number; minutes: number; weekend: number; rollover: number }
    outages: { count: number; minutes: number; largest: { from: number; to: number; missing: number }[] }
    minor: { count: number; minutes: number }
  }
  anomalies?: { kind: 'bad_tick' | 'offset'; message: string; time?: number }[]
  bad_ticks?: number
}
export interface Dataset { id: string; symbol: string; rows: number; base_seconds: number; start: number; end: number; report: Report }
export interface Mapping { delimiter: string; has_header: boolean; datetime_format: string | null; columns: Record<string, number | number[] | null> }
export interface Day { day_tz: string; day_hour: number }
export interface Page { candles: Candle[]; has_older: boolean; has_newer: boolean }
export interface ScriptInfo { name: string; params: Record<string, unknown>; pane: string; error: string | null }
export interface IndicatorResult { timestamps: number[]; series: Record<string, (number | null)[]>; pane: string }
export interface Trade {
  side: 'long' | 'short'; lots: number; entry_time: number; entry_price: number; exit_time: number; exit_price: number
  reason: string; pnl: number; sl: number | null; tp: number | null
  /** absent in runs made before stops could move */
  initial_sl?: number | null; stops?: [number, number][]; r_multiple?: number | null
}
export interface Metrics {
  trades: number; net_profit: number; win_rate: number | null; profit_factor: number | null; expectancy: number | null
  max_drawdown: number; max_drawdown_percent: number
  total_return_percent?: number; cagr?: number | null; return_to_drawdown?: number | null
  yearly?: { year: number; return_percent: number | null }[]
}
export interface RunSummary {
  id: string; created: number; strategy: string; symbol: string; dataset_id: string; timeframe: string; day_tz: string; day_hour: number
  params: Record<string, unknown>; config: Record<string, number>; metrics: Metrics; start: number; end: number
  part?: 'train' | 'test' | null; split?: number
}
export interface Run extends RunSummary { trades: Trade[]; equity: { timestamp: number; equity: number; drawdown: number }[]; skipped_orders: number; fixed_lot_orders?: number; last?: number; warnings?: string[] }

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api${path}`, init)
  const body = await response.json().catch(() => null)
  if (!response.ok) {
    const detail = body?.detail
    throw new Error(typeof detail === 'string' ? detail : detail ? JSON.stringify(detail) : `Server menjawab ${response.status}. Apakah server berjalan?`)
  }
  return body as T
}

const json = (method: string, body: unknown): RequestInit => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

const query = (params: object) =>
  new URLSearchParams(Object.entries(params).filter(([, v]) => v !== undefined && v !== null).map(([k, v]) => [k, String(v)])).toString()

function form(fields: Record<string, string | Blob>) {
  const data = new FormData()
  Object.entries(fields).forEach(([key, value]) => data.append(key, value))
  return { method: 'POST', body: data }
}

export const api = {
  datasets: () => request<Dataset[]>('/datasets'),
  preview: (file: File) => request<{ mapping: Mapping; rows: string[][] }>('/preview', form({ file: file.slice(0, 65536) })),
  importCsv: (file: File, symbol: string, timezone: string, mapping: Mapping) =>
    request<Dataset>('/datasets', form({ file, symbol, timezone, mapping: JSON.stringify(mapping) })),
  deleteDataset: (id: string) => request(`/datasets/${id}`, { method: 'DELETE' }),
  candles: (id: string, params: Day & { timeframe: string; limit?: number; before?: number; after?: number; since?: number; until?: number | null }) =>
    request<Page>(`/datasets/${id}/candles?${query(params)}`),
  step: (id: string, params: Day & { timeframe: string; interval: string; cursor: number }) =>
    request<StepResult>(`/datasets/${id}/replay/step?${query(params)}`),
  drawings: (symbol: string) => request<Drawing[]>(`/drawings/${encodeURIComponent(symbol)}`),
  saveDrawings: (symbol: string, items: Drawing[]) => request(`/drawings/${encodeURIComponent(symbol)}`, json('PUT', items)),
  scripts: (kind: 'strategies' | 'indicators') => request<ScriptInfo[]>(`/scripts/${kind}`),
  indicator: (name: string, body: object) => request<IndicatorResult>(`/indicators/${name}`, json('POST', body)),
  backtest: (body: object) => request<Run>('/backtests', json('POST', body)),
  runs: () => request<RunSummary[]>('/backtests'),
  run: (id: string) => request<Run>(`/backtests/${id}`),
  deleteRun: (id: string) => request(`/backtests/${id}`, { method: 'DELETE' }),
}
