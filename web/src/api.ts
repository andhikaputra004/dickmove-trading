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
  bad_ticks?: number | null  // null: the list was cut off and a seal hides part of it
  anomalies_sealed?: boolean
}
export interface Dataset { id: string; symbol: string; rows: number; base_seconds: number; start: number; end: number; report: Report }
export interface Mapping { delimiter: string; has_header: boolean; datetime_format: string | null; columns: Record<string, number | number[] | null> }
export interface Day { day_tz: string; day_hour: number }
export interface Page { candles: Candle[]; has_older: boolean; has_newer: boolean }
export interface ScriptInfo {
  name: string; params: Record<string, unknown>; pane: string; error: string | null
  warnings?: { line: number; code: string; message: string }[]
  uses_mtf?: boolean; higher_timeframes?: string[]; mtf_params?: string[]
}
export interface IndicatorResult { timestamps: number[]; series: Record<string, (number | null)[]>; pane: string }
export interface Trade {
  side: 'long' | 'short'; lots: number; entry_time: number; entry_price: number; exit_time: number; exit_price: number
  reason: string; pnl: number; sl: number | null; tp: number | null
  /** capture fields (runs made with the DIAGNOSIS capture only) */
  id?: number; flags?: string[]; risk_money?: number | null; mfe_r?: number | null; mae_r?: number | null; costs_total?: number
  /** swap booked on this trade (account currency); absent in runs made before swap existed */
  swap?: number; commission?: number
  /** absent in runs made before stops could move */
  initial_sl?: number | null; stops?: [number, number][]; r_multiple?: number | null
}
export interface Metrics {
  trades: number; net_profit: number; win_rate: number | null; profit_factor: number | null; expectancy: number | null
  max_drawdown: number; max_drawdown_percent: number
  total_return_percent?: number; cagr?: number | null; return_to_drawdown?: number | null
  yearly?: { year: number; return_percent: number | null }[]
  /** daily mark-to-market risk metrics (engine v3); absent in older runs */
  sharpe?: number | null; sortino?: number | null; calmar?: number | null
  var_95?: number | null; cvar_95?: number | null; var_99?: number | null; cvar_99?: number | null
  drawdown_episodes?: Episode[]
}
export interface Episode { start: number; trough: number; recovery: number | null; depth_pct: number; duration_bars: number }
export interface Failed { error: string }
export interface MonteCarlo {
  n_simulations: number; n_trades: number; observed_sharpe: number | null; p_value_sharpe: number | null
  observed_max_dd_percent: number | null; p_value_max_dd: number | null; sharpe_p5: number | null; sharpe_p95: number | null
  max_dd_percent_p95: number | null
  equity_paths: Record<'p5' | 'p25' | 'p50' | 'p75' | 'p95', number[]>; equity_path_index: number[]
}
export interface Bootstrap { ci_lower: number | null; ci_upper: number | null; median_sharpe: number | null; prob_positive: number | null; confidence: number; n_bootstrap: number; n_returns: number }
export interface Validation {
  n_trials: number; n_trials_source: 'request' | 'study' | 'default'; daily_observations: number
  monte_carlo: MonteCarlo | Failed; bootstrap: Bootstrap | Failed; psr: number | null; dsr: number | null
}
export interface CostScenario { multiplier: number; swap: boolean; metrics: Metrics; stop_outs: number }
export interface CostSensitivity { run_id: string; costs: Record<string, number>; scenarios: CostScenario[]; break_even_multiplier: number | null }
export interface RegimePoint { time: number; score: number | null; edge_density: number | null; mean_correlation: number | null; crowded: boolean }
export interface XRay {
  run_ids: string[]; labels: string[]; weights: number[]
  alignment: { days: number; start: number; end: number; join: string; dropped_days: number }
  concentration: { hhi: number; effective_n: number; risk_contribution: number[] | null; diversification_ratio: number | null; top_weight: number }
  volatility: { portfolio_annual: number | null; runs_annual: (number | null)[] }
  metrics: Metrics
  drawdown_episodes: Episode[]
  correlation: { labels: string[]; matrix: (number | null)[][] }
  equity: { time: number; equity: number }[]
  regime: {
    detector: string; window: number; enter: number; exit: number; timeline: RegimePoint[]
    segments: { start: number; end: number; days: number }[]; crowded_share: number; crowded_now: boolean
  }
}
export interface FoldMetrics {
  trades: number | null; net_profit: number | null; win_rate: number | null; profit_factor: number | null
  max_drawdown_percent: number | null; total_return_percent: number | null; sharpe: number | null
}
/** one purged walk-forward fold; ranges are [start, end) bar indices, the *_time fields are candle times */
export interface WalkForwardFold {
  fold: number; train_start: number; train_end: number; test_start: number; test_end: number
  train_start_time: number; train_end_time: number; test_start_time: number; test_end_time: number
  train: FoldMetrics; test: FoldMetrics
}
export interface WalkForwardRun {
  id: string; kind: 'walk-forward'; strategy: string; symbol: string; timeframe: string; start: number; end: number
  n_folds: number; train_ratio: number; embargo_bars: number; folds: WalkForwardFold[]; metrics: Metrics
}
export interface SweepCell {
  params: Record<string, number>; run_id: string | null; error: string | null; dsr: number | null; psr: number | null
  metrics: (Partial<Record<'trades' | 'net_profit' | 'win_rate' | 'profit_factor' | 'max_drawdown_percent' | 'total_return_percent' | 'sharpe' | 'sortino' | 'calmar', number | null>>) | null
}
export interface SweepResult {
  study_id: string; strategy: string; research_mode: string; axes: { param: string; values: number[] }[]
  grid_size: number; max_combinations: number; cells: SweepCell[]; failed: number; trials_before: number; n_trials: number
}
export interface MultiTimeframeRow {
  timeframe: string
  status: 'ok' | 'error'
  run_id: string | null
  higher_timeframes: string[]
  return_pct: number | null
  sharpe: number | null
  max_drawdown: number | null
  max_drawdown_abs: number | null
  profit_factor: number | null
  trades: number | null
  net_profit: number | null
  win_rate: number | null
  error: string | null
}
export interface MultiTimeframeResult {
  strategy: string
  symbol: string
  dataset_id: string
  study_id: string | null
  research_mode: string
  timeframes: string[]
  trials_before: number | null
  n_trials: number | null
  succeeded: number
  failed: number
  rows: MultiTimeframeRow[]
}
export type JobKind = 'backtest' | 'walk-forward' | 'sweep' | 'cost-sensitivity' | 'multi-timeframe' | 'entry-variants' | 'experiment' | 'selection' | 'lab' | 'lab-plan' | 'lab-study'
export interface Job {
  id: string; kind: JobKind; status: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'
  progress: { done: number; total: number; message: string }; cancel_requested: boolean
  error: { status: number; message: string } | null
}
export interface DiagnosisGroup {
  key: string | number; n: number; wins: number; win_rate: number | null; avg_r: number | null; n_r: number; n_without_r: number
  profit_factor: number | null; net_pnl: number; small_sample: boolean; trade_ids: number[]; overlap?: boolean
}
export interface Diagnosis {
  version: number; run_id: string; trades: number; empty: boolean; min_sample: number; htf: string
  definitions: Record<string, string>; warnings: string[]
  dimensions: Record<string, { exclusive: boolean; groups: DiagnosisGroup[]; reconciliation: { n_diff: number; pnl_diff: number } }>
  reconciliation: { ok: boolean; total_n: number; total_pnl: number }
}
export type ReplayStatus = 'hit' | 'miss' | 'truncated' | 'no_target' | 'ambiguous_order' | 'no_risk'
export interface ReplayCase {
  trade_id: number; side: 'long' | 'short'; exit_time: number; status: ReplayStatus; truncated: boolean; window_minutes: number
  target_r: number | null; minutes_to_target: number | null; max_favorable_r: number | null; max_adverse_r: number | null; final_move_r: number | null
}
export interface ReplaySl {
  version: number; run_id: string; n: number; timeframe: string; include_trail: boolean; cases: ReplayCase[]
  summary: { cases: number; by_status: Record<ReplayStatus, number>; evaluable: number; hit_rate: number | null; median_minutes_to_target: number | null
    p25_minutes_to_target: number | null; p75_minutes_to_target: number | null; avg_max_favorable_r: number | null; small_sample: boolean }
  definitions: Record<string, string>
}
export interface EfficiencyStat { n: number; mean: number | null; median: number | null }
export interface CostBridge {
  trades: number; gross: number; spread: number; slippage: number; commission: number; swap_cost: number; costs_total: number; net: number
  cost_share_pct: number | null; reconciliation: number; definition: string
}
export interface EntryTiming {
  trade_id: number; source: 'market' | 'pending'; delay_minutes: number; signal_close: number | null; entry_vs_signal_r: number | null
}
export interface EntryExit {
  version: number; run_id: string; definitions: Record<string, string>; timing: EntryTiming[]
  efficiency: { trades: number; n_ambiguous: number; small_sample: boolean
    metrics: Record<string, EfficiencyStat & { denominator: string }>; by_outcome: Record<'win' | 'loss', Record<string, EfficiencyStat>> }
  cost_bridge: CostBridge
  stress?: { engine_gross: number | null; bridge_gross: number; difference: number | null; note: string; break_even_multiplier: number | null }
}
export interface VariantSummary {
  trades: number; filled: number; not_filled: number; skipped: number; unresolved: number; matches_original: number
  variant_total: number; original_total: number; delta_pnl: number; filled_delta: number
  missed_winners: number; missed_winners_pnl: number; avoided_losers: number; avoided_losers_pnl: number; small_sample: boolean
}
export interface EntryVariants {
  version: number; run_id: string; trades_considered: number; trades_total: number; limited: boolean
  unsupported: { trade_id: number; reason: string }[]; definition: string
  variants: { name: string; kind: string; summary: VariantSummary; cases: { trade_id: number; status: string; pnl: number | null; original_pnl: number }[] }[]
}
export interface ExperimentChange { type: 'param' | 'exclude'; name?: string; value?: number; dimension?: string; values?: (string | number)[] }
export interface Finding {
  id: string; rule: string; title: string; statement: string; sample_size: number; strength: 'strong' | 'weak'
  evidence: { trade_ids: number[]; trade_count: number; metrics: Record<string, number | null> }
  uncertainty: { method: string; level: number; low: number | null; high: number | null; note: string | null }
  hypothesis: { text: string; experiment: ExperimentChange | null; note: string | null }
  recommendation: string | null; withheld_reason: string | null
}
export interface Findings { version: number; run_id: string; seed: number; trades: number; findings: Finding[]; note: string }
export interface SelectionRow {
  index: number; rank: number; params: Record<string, number>; eligible: boolean; reason?: string; score: number | null
  test_trades: number; expectancy: number | null; cost_expectancy: number | null; worst_drawdown_percent: number; stability: number; sensitivity: number
  percentiles: Record<string, number> | null
}
export interface SelectionFold { fold: number; candidate: number | null; params: Record<string, number> | null; train_expectancy: number | null; test_expectancy: number | null; degradation_percent: number | null; oos_percentile: number | null }
export interface SelectionOverfitting {
  n_candidates: number; n_folds: number; n_backtests: number; folds: SelectionFold[]
  mean_degradation_percent: number | null; walk_forward_efficiency: number | null; mean_oos_percentile: number | null; share_below_median: number | null
}
export interface SelectionFinal {
  status: 'ok' | 'failed'; candidate: number | null; params: Record<string, unknown> | null; start: number; end: number; run_id?: string
  error?: string; expectancy?: number | null; development_expectancy?: number | null; gap?: number | null
}
export interface SelectionStudy {
  id: string; created: number; status: 'created' | 'running' | 'ranked' | 'locked' | 'final_evaluated'; name: string | null; symbol: string; strategy: string; timeframe: string
  axes: { param: string; values: number[] }[]; candidates: { index: number; params: Record<string, number> }[]
  criteria: { weights: Record<string, number>; cost_multiplier: number; min_test_trades: number; saved_at: number }
  development: { start: number; end: number }; final_period: { start: number; end: number; sealed: boolean; fraction: number }
  contamination: string[]; ranking: SelectionRow[] | null; overfitting: SelectionOverfitting | null
  locked: { candidate: number; params: Record<string, unknown>; at: number } | null; final?: SelectionFinal | null
}
export interface SelectionAuditRow { seq: number; ts: number; action: string; detail: Record<string, unknown> }
export interface ExperimentRecord {
  id: string; created: number; run_id: string; finding_id: string | null; hypothesis: string | null; seed: number
  change: ExperimentChange | unknown; status: 'succeeded' | 'failed' | 'rejected' | 'no_signals'; error: string | null
  baseline_run_id: string; variant_run_id: string | null; strategy: { name: string; sha256: string } | null; dataset: { id: string; sha256: string } | null
  comparison: null | { verdict: 'better' | 'worse' | 'inconclusive' | 'insufficient_evidence'; reason: string | null
    baseline: { trades: number; expectancy: number | null }; variant: { trades: number; expectancy: number | null }
    delta: Record<string, number | null>; ci_expectancy_delta: { low: number; high: number; level: number } | null }
}
export interface RunSummary {
  kind?: string
  id: string; created: number; strategy: string; symbol: string; dataset_id: string; timeframe: string; day_tz: string; day_hour: number
  params: Record<string, unknown>; config: Record<string, number>; metrics: Metrics; start: number; end: number
  part?: 'train' | 'test' | null; split?: number; higher_timeframes?: string[]
  decision_log?: { rows: number }
}
export interface DecisionSummary {
  bars: number; reasons: Record<string, number>; setups: number; signal: number; cancelled_trend: number; running: number
  outcomes: Record<string, number>; reclaim_rate: number | null; fill_rate: number | null
}
export interface DecisionItem {
  bar: number; open_ms: number; decision_ms: number; observed_ms: number; code: string; side: 'long' | 'short' | null
  htf_open_ms: number | null; htf_end_ms: number | null; fast: number | null; slow: number | null; ma_prev: number | null; ma_now: number | null
  prev_close: number | null; close: number | null; atr: number | null; fill_price: number | null; status: string | null
  outcome_ms: number | null; trade: number | null; setup: number | null
}
export interface OrderRecord {
  id: number; side: 'long' | 'short'; kind: 'limit' | 'stop'; price: number; sl: number | null; tp: number | null
  placed_at: number; expires_at: number; status: 'filled' | 'expired' | 'cancelled' | 'rejected' | 'open_at_end'
  status_time: number | null; fill_price: number | null; reason: string | null
}
export interface Run extends RunSummary { trades: Trade[]; equity: { timestamp: number; equity: number; drawdown: number }[]; skipped_orders: number; fixed_lot_orders?: number; last?: number; warnings?: string[]
  orders?: OrderRecord[]
  capture?: { version: number; legacy: boolean; trades: number; flagged: Record<string, number>; note: string }
  engine_version?: string; stop_outs?: { time: number; side: string; equity: number }[]; validation?: Validation
  snapshot?: { research_mode?: string; study_id?: string | null; trial_count?: number } }

export interface LabDraft {
  name: string; hypothesis: string; dataset_id: string; holdout_fraction: number; tick?: number | null
  rule: { wait_bars: number; hold_bars: number; lockout_bars: number; target_r: number; [key: string]: number }
  costs: { spread: number; slippage: number; commission: number; swap_long: number; swap_short: number; [key: string]: number }
  account: { capital: number; lots: number; contract_size: number; [key: string]: number | string }
  folds: { n_folds: number; train_ratio: number; embargo_bars: number }
  criteria: { delta_bp: number; max_drawdown_percent: number; min_fills: number; block_days: number; replicates: number; seed: number }
}
export interface LabFold { fold: number; train_start: number; train_end: number; test_start: number; test_end: number }
export interface LabPlan {
  symbol: string; holdout_start: number; holdout_end: number; tick: number; changed: string[]; family_trials: number
  seen_before: { runs: string[]; final_evaluations: string[] }; suggested_contract_size: number | null; folds?: LabFold[]
}
export interface LabAttempt { id: string; attempt_no: number; status: 'running' | 'succeeded' | 'failed' | 'cancelled'; created: number; error: string | null }
export interface LabProtocol {
  id: string; family_id: string; parent_id: string | null; status: 'draft' | 'frozen' | 'running' | 'reviewed' | 'failed'
  draft: LabDraft; attempts: LabAttempt[]; frozen?: { digest: string; plan: LabPlan }
}
export interface LabPopulation { days_total: number; days_used: number; days_excluded: number; mean_all_bp: number; mean_used_bp: number | null; fallback: boolean }
export interface LabInterval { estimate: number; ci_low: number | null; ci_high: number | null; p: number; n: number; block: number; population?: LabPopulation }
export interface LabArm {
  fills: number; orders: number; opportunities: number; pnl: number; gross: number; spread_cost: number; slippage_cost: number
  commission: number; swap: number; max_drawdown_percent: number; win_rate: number | null; exposure: number
}
export interface LabFoldResult extends LabFold { train_accepted: number; arms: Record<'control' | 'bos', Record<'base' | 'x1.5' | 'x2', LabArm>> }
export interface LabView {
  attempt: LabAttempt
  evidence: null | {
    primary: LabInterval; sensitivity: Record<string, LabInterval>; stress: Record<string, number>; p_adj: number; comparisons: number
    fragile: boolean; autocorrelation: number; verdict: { outcome: 'insufficient' | 'not_passed' | 'descriptive' | 'review'; reasons: string[] }
    daily_diff: { fold: number; session_date: string; bp: number }[]
  }
  folds?: LabFoldResult[]
  funnel?: Record<'control' | 'bos', { steps: Record<string, number>; rejected: Record<string, number> }>
}
export interface LabEvent {
  fold: number; arm: 'control' | 'bos'; setup_id: string; seq: number; type: string; observed_at: number; available_at: number
  decision_at: number | null; htf_end: number | null; reason: string | null; order_id: string | null; trade_id: number | null
  direction?: number; level?: number | null; wick?: number | null; htf_high?: number | null; htf_low?: number | null
  pivot_price?: number | null; pivot_at?: number | null; stop?: number; price?: number; pnl?: number
}
export interface LabAuditRow { seq: number; ts: number; action: string; detail: Record<string, unknown> }

export type ProjectStatus = 'active' | 'paused' | 'completed' | 'archived'
export type ProjectItemKind = 'run' | 'experiment' | 'selection_study'
export interface ProjectCounts {
  runs: number; experiments: number; selection_studies: number; locks: number; hypotheses: number
}
export interface ProjectSummaryCounts extends ProjectCounts {
  runs_backtest: number; runs_walk_forward: number; runs_deleted: number; runs_sealed: number
  experiments_by_status: Record<string, number>; experiments_by_verdict: Record<string, number>
  selection_studies_by_status: Record<string, number>; active_seals: number
}
export interface ProjectRunItem {
  id: string; attached_at: number; deleted: boolean; sealed: boolean; sealed_note?: string | null
  locked: boolean; legacy: boolean; kind: string | null; strategy: string | null; symbol: string | null
  dataset_id?: string | null; timeframe: string | null; start: number | null; end: number | null
  created: number | null; metrics: Metrics | null; research_mode: string | null; study_id: string | null
  part: 'train' | 'test' | null; higher_timeframes: string[]
}
export interface ProjectExperimentItem {
  id: string; attached_at: number; deleted: boolean; sealed: boolean; sealed_note?: string | null
  created?: number; status?: string; error?: string | null; baseline_run_id?: string; variant_run_id?: string | null
  finding_id?: string | null; hypothesis?: string | null; change?: unknown; seed?: number
  comparison?: ExperimentRecord['comparison']
}
export interface ProjectStudyItem {
  id: string; attached_at: number; deleted: boolean; name?: string | null; status?: SelectionStudy['status']
  symbol?: string; strategy?: string; timeframe?: string; created?: number; seal_active?: boolean
  development?: { start: number; end: number }; final_period?: { start: number; end: number; sealed: boolean; fraction: number }
  locked?: SelectionStudy['locked']; final?: SelectionFinal | null; contamination?: string[]
}
export interface ProjectLockItem {
  run_id: string; strategy_sha256: string; dataset_sha256: string; start: number | null; end: number | null
  run_deleted: boolean; sealed: boolean; strategy: string | null; symbol: string | null; timeframe: string | null
}
export interface ProjectSummary {
  project_id: string; version: number; counts: ProjectSummaryCounts; symbols: string[]; strategies: string[]
  date_range: { start: number; end: number } | null; latest_run: ProjectRunItem | null
  latest_hypothesis: { id: string; title: string; latest_rev: number; updated_at: number } | null
  items: {
    runs: ProjectRunItem[]; experiments: ProjectExperimentItem[]
    selection_studies: ProjectStudyItem[]; locks: ProjectLockItem[]
  }
}
export interface Project {
  id: string; version?: number; name: string; thesis: string; goal: string; status: ProjectStatus
  created_at: number; updated_at: number; archived_at: number | null; counts: ProjectCounts
}
export interface ProjectDetail extends Omit<Project, 'counts'> {
  counts: ProjectSummaryCounts; summary: ProjectSummary
}
export interface HypothesisRevision {
  hypothesis_id: string; rev: number; created_at: number; body: string; change_note: string
  linked_run_id: string | null; linked_experiment_id: string | null
}
export interface HypothesisNote {
  id: string; project_id: string; title: string; created_at: number; updated_at: number
  latest_rev: number; latest_revision: HypothesisRevision | null
}
export interface RevisionDiffLine {
  kind: 'equal' | 'added' | 'removed'; old_line: number | null; new_line: number | null; text: string
}
export interface RevisionDiff {
  hypothesis_id: string; project_id: string; title: string; from_rev: number; to_rev: number
  from_created_at: number; to_created_at: number; changed: boolean
  summary: { added_lines: number; removed_lines: number; unchanged_lines: number }
  lines: RevisionDiffLine[]; unified_diff: string
}

export class HttpError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api${path}`, init)
  const body = await response.json().catch(() => null)
  if (!response.ok) {
    const detail = body?.detail
    throw new HttpError(response.status, typeof detail === 'string' ? detail : detail ? JSON.stringify(detail) : `Server menjawab ${response.status}. Apakah server berjalan?`)
  }
  return body as T
}

export const json = (method: string, body: unknown): RequestInit => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

const query = (params: object) =>
  new URLSearchParams(Object.entries(params).filter(([, v]) => v !== undefined && v !== null).map(([k, v]) => [k, String(v)])).toString()

function form(fields: Record<string, string | Blob>) {
  const data = new FormData()
  Object.entries(fields).forEach(([key, value]) => data.append(key, value))
  return { method: 'POST', body: data }
}

export const api = {
  labProtocols: () => request<LabProtocol[]>('/lab/protocols'),
  labCreate: (draft: LabDraft) => request<LabProtocol>('/lab/protocols', json('POST', draft)),
  labUpdate: (id: string, draft: LabDraft) => request<LabProtocol>(`/lab/protocols/${id}`, json('PUT', draft)),
  labDuplicate: (id: string) => request<LabProtocol>(`/lab/protocols/${id}/duplicate`, { method: 'POST' }),
  labMigrate: (id: string) => request<LabProtocol>(`/lab/protocols/${id}/migrate`, { method: 'POST' }),
  labPreview: (id: string) => request<LabPlan>(`/lab/protocols/${id}/preview`),
  labFreeze: (id: string) => request<LabProtocol>(`/lab/protocols/${id}/freeze`, { method: 'POST' }),
  labAttempt: (id: string) => request<LabView>(`/lab/attempts/${id}`),
  labEvents: (id: string) => request<LabEvent[]>(`/lab/attempts/${id}/events`),
  labAudit: (id: string) => request<LabAuditRow[]>(`/lab/protocols/${id}/audit`),
  labStudy: <T>(id: string) => request<T>(`/lab/studies/${id}`),
  labEvidence: <T>(protocolId: string) => request<T>(`/lab/evidence?${query({ protocol_id: protocolId })}`),
  labDraftAsk: <T>(body: object) => request<T>('/lab/drafts', json('POST', body)),
  labDraftSave: (id: string) => request<LabProtocol>(`/lab/drafts/${id}/save`, { method: 'POST' }),
  labPlans: <T>() => request<T>('/lab/plans'),
  labPlanPreview: <T>(body: object) => request<T>('/lab/plans/preview', json('POST', body)),
  labPlanSubmit: <T>(body: object, key: string) => {
    const init = json('POST', body)
    return request<T>('/lab/plans', { ...init, headers: { ...init.headers, 'Idempotency-Key': key } })
  },
  labPlanCancel: <T>(id: string) => request<T>(`/lab/plans/${id}/cancel`, { method: 'POST' }),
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
  runs: (params?: { project_id?: string; unassigned?: boolean }) => {
    const qs = params ? query(params) : ''
    return request<RunSummary[]>(qs ? `/backtests?${qs}` : '/backtests')
  },
  run: (id: string) => request<Run>(`/backtests/${id}`),
  validate: (id: string, body: object = {}) => request<Validation>(`/runs/${id}/validate`, json('POST', body)),
  costSensitivity: (runId: string) => request<CostSensitivity>('/research/cost-sensitivity', json('POST', { run_id: runId })),
  xray: (runIds: string[]) => request<XRay>('/portfolio/xray', json('POST', { run_ids: runIds })),
  walkForward: (body: object) => request<WalkForwardRun>('/backtests/walk-forward', json('POST', body)),
  sweep: (body: object) => request<SweepResult>('/backtests/sweep', json('POST', body)),
  multiTimeframe: (body: object) => request<MultiTimeframeResult>('/backtests/multi-timeframe', json('POST', body)),
  createJob: (kind: JobKind, body: object) => request<Job>('/jobs', json('POST', { kind, request: body })),
  job: (id: string) => request<Job>(`/jobs/${id}`),
  jobResult: <T>(id: string) => request<T>(`/jobs/${id}/result`),
  cancelJob: (id: string) => request<Job>(`/jobs/${id}/cancel`, { method: 'POST' }),
  exportUrl: (id: string, file: 'trades.csv' | 'equity.csv' | 'export.json' | 'report.html') => `/api/runs/${id}/${file}`,
  decisions: (id: string, params: { after?: number; code?: string } = {}) =>
    request<{ items: DecisionItem[]; next_after: number | null }>(`/runs/${id}/decisions${params.after != null || params.code ? `?${query(params)}` : ''}`),
  decisionSummary: (id: string) => request<DecisionSummary>(`/runs/${id}/decisions/summary`),
  diagnosis: (id: string, params: { htf?: string; min_sample?: number } = {}) => request<Diagnosis>(`/runs/${id}/diagnosis?${query(params)}`),
  entryExit: (id: string, stress = false) => request<EntryExit>(`/runs/${id}/entry-exit?${query({ stress: stress || undefined })}`),
  findings: (id: string, seed = 42) => request<Findings>(`/runs/${id}/findings?seed=${seed}`),
  experiments: (params?: { project_id?: string; unassigned?: boolean }) => {
    const qs = params ? query(params) : ''
    return request<ExperimentRecord[]>(qs ? `/experiments?${qs}` : '/experiments')
  },
  studies: (params?: { project_id?: string; unassigned?: boolean }) => {
    const qs = params ? query(params) : ''
    return request<SelectionStudy[]>(qs ? `/selection?${qs}` : '/selection')
  },
  createStudy: (body: object) => request<SelectionStudy>('/selection', json('POST', body)),
  lockStudy: (id: string, candidate: number) => request<SelectionStudy>(`/selection/${id}/lock`, json('POST', { candidate })),
  evaluateFinal: (id: string) => request<SelectionStudy>(`/selection/${id}/evaluate-final`, { method: 'POST' }),
  studyAudit: (id: string) => request<SelectionAuditRow[]>(`/selection/${id}/audit`),
  replaySl: (id: string, params: { n?: number; include_trail?: boolean }) => request<ReplaySl>(`/runs/${id}/replay-sl?${query(params)}`),
  replaySlCsvUrl: (id: string, n: number) => `/api/runs/${id}/replay-sl.csv?n=${n}`,
  diagnosisCsvUrl: (id: string) => `/api/runs/${id}/diagnosis.csv`,
  walkForwardCsvUrl: (id: string) => `/api/runs/${id}/walk-forward.csv`,
  deleteRun: (id: string) => request(`/backtests/${id}`, { method: 'DELETE' }),
  projects: (params?: { status?: string; q?: string }) => {
    const qs = params ? query(params) : ''
    return request<Project[]>(qs ? `/projects?${qs}` : '/projects')
  },
  project: (id: string) => request<ProjectDetail>(`/projects/${id}`),
  createProject: (body: { name: string; thesis?: string; goal?: string; status?: ProjectStatus }) =>
    request<Project>('/projects', json('POST', body)),
  updateProject: (id: string, body: Partial<{ name: string; thesis: string; goal: string; status: ProjectStatus }>) =>
    request<Project>(`/projects/${id}`, json('PATCH', body)),
  deleteProject: (id: string) => request<{ deleted: string }>(`/projects/${id}`, { method: 'DELETE' }),
  attachProjectItem: (projectId: string, kind: ProjectItemKind, item_id: string) =>
    request<{ project_id: string; item_kind: ProjectItemKind; item_id: string; attached_at: number; already_attached: boolean }>(
      `/projects/${projectId}/items`, json('POST', { kind, item_id })),
  detachProjectItem: (projectId: string, kind: ProjectItemKind, itemId: string) =>
    request<{ detached: boolean }>(`/projects/${projectId}/items/${kind}/${encodeURIComponent(itemId)}`, { method: 'DELETE' }),
  hypotheses: (projectId: string) => request<HypothesisNote[]>(`/projects/${projectId}/hypotheses`),
  createHypothesis: (projectId: string, body: { title: string; body: string; change_note?: string; linked_run_id?: string | null; linked_experiment_id?: string | null }) =>
    request<HypothesisNote>(`/projects/${projectId}/hypotheses`, json('POST', body)),
  hypothesisRevisions: (projectId: string, noteId: string) =>
    request<{ hypothesis: HypothesisNote; revisions: HypothesisRevision[] }>(`/projects/${projectId}/hypotheses/${noteId}/revisions`),
  createHypothesisRevision: (projectId: string, noteId: string, body: { body: string; change_note?: string; linked_run_id?: string | null; linked_experiment_id?: string | null }) =>
    request<HypothesisNote>(`/projects/${projectId}/hypotheses/${noteId}/revisions`, json('POST', body)),
  diffHypothesis: (projectId: string, noteId: string, from_rev: number, to_rev: number) =>
    request<RevisionDiff>(`/projects/${projectId}/hypotheses/${noteId}/diff?${query({ from_rev, to_rev })}`),
  projectExportUrl: (projectId: string, kind: 'md' | 'md-diff' | 'json') =>
    kind === 'json' ? `/api/projects/${projectId}/export.json`
      : kind === 'md-diff' ? `/api/projects/${projectId}/export.md?include_diff=true`
        : `/api/projects/${projectId}/export.md`,
}
