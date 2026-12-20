import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { ExperimentRecord, Finding, Findings } from '../src/api'
import { describeChange, ExperimentsView, FindingsPanel, FindingsView } from '../src/FindingsPanel'

const finding = (id: string, strong: boolean): Finding => ({
  id, rule: 'F-GROUP', title: `Kelompok rugi ${id}`, statement: 'rata-rata -0.5 R', sample_size: strong ? 40 : 8, strength: strong ? 'strong' : 'weak',
  evidence: { trade_ids: [1, 2, 3], trade_count: 3, metrics: {} }, uncertainty: { method: 'bootstrap rata-rata R', level: 0.95, low: -0.9, high: -0.1, note: null },
  hypothesis: { text: 'Menghindari entry menaikkan expectancy', experiment: { type: 'exclude', dimension: 'hour', values: [3] }, note: null },
  recommendation: strong ? 'Uji eksperimen: kecualikan jam 3' : null, withheld_reason: strong ? null : 'sampel kecil (n=8, minimum 30)',
})
const report = (items: Finding[]): Findings => ({ version: 1, run_id: 'r', seed: 42, trades: 50, findings: items, note: 'catatan umum' })

describe('FindingsView', () => {
  const html = renderToStaticMarkup(<FindingsView report={report([finding('a', true), finding('b', false)])} onTest={() => {}} />)
  it('shows sample, uncertainty and hypothesis on every finding', () => {
    expect(html.match(/data-testid="finding"/g)).toHaveLength(2)
    expect(html.match(/Sampel:/g)).toHaveLength(2)
    expect(html.match(/Ketidakpastian/g)).toHaveLength(2)
    expect(html.match(/Hipotesis:/g)).toHaveLength(2)
  })
  it('gives a recommendation only to the strong one and a reason to the weak one', () => {
    expect(html.match(/data-testid="recommendation"/g)).toHaveLength(1)
    expect(html).toContain('Rekomendasi ditahan: sampel kecil (n=8, minimum 30)')
    expect(html).toContain('bukti lemah')
  })
  it('offers the experiment button only when a lever exists and a handler is given', () => {
    expect(html.match(/Uji hipotesis/g)).toHaveLength(2)
    const none = renderToStaticMarkup(<FindingsView report={report([{ ...finding('c', true), hypothesis: { text: 'x', experiment: null, note: 'belum ada tuas' } }])} onTest={() => {}} />)
    expect(none).not.toContain('Uji hipotesis')
    expect(none).toContain('belum ada tuas')
  })
  it('says why when nothing was found', () => expect(renderToStaticMarkup(<FindingsView report={report([])} />)).toContain('catatan umum'))
})

describe('ExperimentsView', () => {
  const record = (status: ExperimentRecord['status'], extra: Partial<ExperimentRecord> = {}): ExperimentRecord => ({
    id: status, created: 1, run_id: 'r', finding_id: null, hypothesis: null, seed: 7, change: { type: 'param', name: 'every', value: 9 }, status, error: null,
    baseline_run_id: 'r', variant_run_id: 'v', strategy: null, dataset: null, comparison: null, ...extra,
  })
  it('lists failed and refused attempts next to the finished ones', () => {
    const html = renderToStaticMarkup(<ExperimentsView records={[
      record('succeeded', { comparison: { verdict: 'insufficient_evidence', reason: 'Trade terlalu sedikit', baseline: { trades: 5, expectancy: 1 }, variant: { trades: 4, expectancy: 2 }, delta: { expectancy: 1 }, ci_expectancy_delta: { low: -1, high: 3, level: 0.95 } } }),
      record('failed', { error: 'ZeroDivisionError' }), record('rejected', { error: 'Satu eksperimen = satu perubahan' }), record('no_signals')]} />)
    expect(html.match(/data-testid="experiment-row"/g)).toHaveLength(4)
    for (const text of ['Selesai', 'Gagal', 'Ditolak', 'Tanpa sinyal', 'Bukti kurang', 'ZeroDivisionError', 'parameter every = 9']) expect(html).toContain(text)
  })
  it('describes changes and an empty log', () => {
    expect(describeChange({ type: 'exclude', dimension: 'weekday', values: ['mon', 'tue'] })).toBe('kecualikan weekday: mon, tue')
    expect(describeChange([1, 2])).toBe('[1,2]')
    expect(renderToStaticMarkup(<ExperimentsView records={[]} />)).toContain('Belum ada eksperimen')
  })
})

describe('FindingsPanel', () => {
  it('starts by building the findings and a log', () => {
    const html = renderToStaticMarkup(<FindingsPanel runId="abc" />)
    expect(html).toContain('Menyusun temuan')
    expect(html).toContain('Catatan eksperimen')
  })
})
