import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { Population } from '../src/LabCharts'

// the audit's sign reversal: 80 normal days, then a 19 day stretch at -10 that is too short for a batch
const reversal = { days_total: 99, days_used: 80, days_excluded: 19, mean_all_bp: -1.18239, mean_used_bp: 0.9118, fallback: false }

describe('Population', () => {
  it('shows both means and the three day counts', () => {
    const html = renderToStaticMarkup(<Population of={reversal} />)
    for (const words of ['total 99', 'dipakai 80', 'dikecualikan 19', 'rerata semua hari -1.18 bp', 'rerata hari dipakai 0.91 bp']) expect(html).toContain(words)
    expect(html).not.toContain('FALLBACK')
  })
  it('marks the fallback to every day', () => {
    const html = renderToStaticMarkup(<Population of={{ ...reversal, days_used: 0, days_excluded: 99, mean_used_bp: null, fallback: true }} />)
    expect(html).toContain('FALLBACK')
    expect(html).toContain('dipakai 0')
  })
  it('says when a stored result did not record it', () => {
    expect(renderToStaticMarkup(<Population />)).toContain('tidak tercatat')
  })
})
