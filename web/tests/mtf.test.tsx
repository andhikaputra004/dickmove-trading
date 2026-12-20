import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { Dataset, MultiTimeframeResult, ScriptInfo } from '../src/api'
import { runHtfBadge, strategyHtfBadge } from '../src/BacktestPanel'
import { allowedTimeframes, MultiTimeframePanel, MultiTimeframeView } from '../src/MultiTimeframe'
import { ParamsForm } from '../src/ParamsForm'
import { isTimeframeParam, sortTimeframes } from '../src/timeframes'

const dataset = (base_seconds = 60): Dataset => ({
  id: 'ds1', symbol: 'XAUUSD', rows: 1000, base_seconds, start: 0, end: 86_400_000,
  report: { duplicates: 0, out_of_order: 0, invalid_ohlc: 0, gaps: 0, base_seconds, dense_from: 0, largest_gaps: [] },
})

const mtfResult: MultiTimeframeResult = {
  strategy: 'mtf_trend_pullback', symbol: 'XAUUSD', dataset_id: 'ds1', study_id: 'mtf-s1',
  research_mode: 'explore', timeframes: ['M15', 'H1', 'D1'], trials_before: 0, n_trials: 2,
  succeeded: 2, failed: 1,
  rows: [
    {
      timeframe: 'M15', status: 'ok', run_id: 'r-m15', higher_timeframes: ['H4'],
      return_pct: 4.5, sharpe: 1.42, max_drawdown: 2.1, max_drawdown_abs: 210,
      profit_factor: 1.85, trades: 18, net_profit: 450, win_rate: 55.6, error: null,
    },
    {
      timeframe: 'H1', status: 'ok', run_id: 'r-h1', higher_timeframes: ['H4'],
      return_pct: -1.2, sharpe: -0.3, max_drawdown: 3.4, max_drawdown_abs: 340,
      profit_factor: 0.88, trades: 7, net_profit: -120, win_rate: 42.9, error: null,
    },
    {
      timeframe: 'D1', status: 'error', run_id: null, higher_timeframes: [],
      return_pct: null, sharpe: null, max_drawdown: null, max_drawdown_abs: null,
      profit_factor: null, trades: null, net_profit: null, win_rate: null,
      error: 'Timeframe H4 lebih rendah daripada timeframe strategi (D1); ctx.tf hanya untuk timeframe yang sama atau lebih tinggi.',
    },
  ],
}

describe('timeframes & ParamsForm', () => {
  it('detects timeframe parameter names and timeframe code values', () => {
    expect(isTimeframeParam('htf', 'H4')).toBe(true)
    expect(isTimeframeParam('higher_timeframe', 'custom')).toBe(true)
    expect(isTimeframeParam('trend_tf', 'D1')).toBe(true)
    expect(isTimeframeParam('exit_mode', 'A')).toBe(false)
    expect(isTimeframeParam('fast', 10)).toBe(false)
    expect(isTimeframeParam('allow_short', true)).toBe(false)
    expect(sortTimeframes(['D1', 'H4', 'D1', 'M15', 'X9'])).toEqual(['M15', 'H4', 'D1'])
  })

  it('renders timeframe params as Dropdown comboboxes and regular params as inputs', () => {
    const html = renderToStaticMarkup(
      <ParamsForm
        values={{ htf: 'H4', higher_timeframe: 'D1', bias_tf: 'W1', fast: 5, exit_mode: 'A', allow_short: true }}
        onChange={() => {}}
      />,
    )
    expect(html).toContain('role="combobox"')
    expect(html).toContain('aria-label="htf"')
    expect(html).toContain('aria-label="higher_timeframe"')
    expect(html).toContain('aria-label="bias_tf"')
    expect(html).toContain('type="number"')
    expect(html).toContain('value="A"')
  })
})

describe('HTF badges', () => {
  it('formats strategy HTF badge with live param overrides and handles non-MTF scripts', () => {
    const plain: ScriptInfo = { name: 'ma_cross', params: { fast: 10 }, pane: 'main', error: null, uses_mtf: false, higher_timeframes: [], mtf_params: [] }
    expect(strategyHtfBadge(plain, { fast: 10 })).toBeNull()

    const paramMtf: ScriptInfo = {
      name: 'mtf_trend_pullback', params: { htf: 'H4' }, pane: 'main', error: null,
      uses_mtf: true, higher_timeframes: ['H4'], mtf_params: ['htf'],
    }
    expect(strategyHtfBadge(paramMtf, { htf: 'H4' })).toBe('MTF · HTF: H4')
    expect(strategyHtfBadge(paramMtf, { htf: 'D1' })).toBe('MTF · HTF: D1')

    const literalMtf: ScriptInfo = {
      name: 'dual', params: {}, pane: 'main', error: null,
      uses_mtf: true, higher_timeframes: ['H4', 'D1'], mtf_params: [],
    }
    expect(strategyHtfBadge(literalMtf, {})).toBe('MTF · HTF: H4, D1')

    const dynamicMtf: ScriptInfo = { name: 'dyn', params: {}, pane: 'main', error: null, uses_mtf: true, higher_timeframes: [], mtf_params: [] }
    expect(strategyHtfBadge(dynamicMtf, {})).toBe('MTF · ctx.tf')
  })

  it('formats run HTF badge only when higher_timeframes is non-empty', () => {
    expect(runHtfBadge({ higher_timeframes: ['H4', 'D1'] })).toBe('HTF: H4, D1')
    expect(runHtfBadge({ higher_timeframes: [] })).toBeNull()
    expect(runHtfBadge({})).toBeNull()
  })
})

describe('MultiTimeframePanel & MultiTimeframeView', () => {
  it('filters allowed timeframes by dataset base_seconds', () => {
    expect(allowedTimeframes(60)).toEqual(['M5', 'M15', 'M30', 'H1', 'H4', 'D1', 'W1'])
    expect(allowedTimeframes(3600)).toEqual(['H1', 'H4', 'D1', 'W1'])
  })

  it('renders presets, timeframe checkboxes, and governance reasons in MultiTimeframePanel', () => {
    const baseProps = {
      dataset: dataset(60), day: { day_tz: 'America/New_York', day_hour: 17 }, strategy: 'mtf_trend_pullback',
      params: { htf: 'H4' }, config: {}, start: '', end: '', mode: 'explore', study: '', result: null, onRun: () => {},
    }
    const html = renderToStaticMarkup(<MultiTimeframePanel {...baseProps} />)
    expect(html).toContain('Multi-timeframe')
    expect(html).toContain('Intraday')
    expect(html).toContain('Swing')
    expect(html).toContain('Semua')
    expect(html).toContain('Jalankan multi-timeframe')
    expect(html).toContain('M15, H1, H4')

    const strictHtml = renderToStaticMarkup(<MultiTimeframePanel {...baseProps} mode="strict" study="" />)
    expect(strictHtml).toContain('Mode strict wajib memakai Study ID')

    const lockedHtml = renderToStaticMarkup(<MultiTimeframePanel {...baseProps} mode="locked" study="s1" />)
    expect(lockedHtml).toContain('Mode locked hanya mengizinkan satu kali jalan')
  })

  it('renders per-timeframe comparison rows, HTF column, inline HTF errors, and compare action', () => {
    const html = renderToStaticMarkup(<MultiTimeframeView result={mtfResult} onOpen={() => {}} onCompare={() => {}} />)
    expect(html).toContain('aria-label="Perbandingan multi-timeframe"')
    expect(html).toContain('data-testid="mtf-succeeded">2/3')
    expect(html).toContain('data-testid="mtf-failed">1')
    expect(html).toContain('data-testid="mtf-trials">2')
    expect(html).toContain('Bandingkan (2)')
    expect(html.match(/data-testid="mtf-row"/g)).toHaveLength(3)
    expect(html).toContain('data-testid="mtf-htf-M15">H4')
    expect(html).toContain('data-testid="mtf-row-error"')
    expect(html).toContain('Timeframe H4 lebih rendah daripada timeframe strategi (D1)')
    expect(html).toContain('Lihat')
  })
})
