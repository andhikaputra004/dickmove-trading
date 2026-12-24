import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { Dataset } from '../src/api'
import { ImportReport } from '../src/ImportDialog'

const dataset = (report: Partial<Dataset['report']>): Dataset => ({
  id: 'd', symbol: 'XAUUSD', rows: 10, base_seconds: 60, start: 0, end: 600_000,
  report: { duplicates: 0, out_of_order: 0, invalid_ohlc: 0, gaps: 0, largest_gaps: [], base_seconds: 60, dense_from: 0, ...report },
})

describe('the import report under a seal', () => {
  it('says that anomalies were hidden and prints no null', () => {
    const html = renderToStaticMarkup(<ImportReport done={dataset({ anomalies: [], bad_ticks: null, anomalies_sealed: true })} />)
    expect(html).toContain('periode tersegel disembunyikan')
    expect(html).not.toMatch(/null|undefined|NaN/)
  })

  it('says nothing about seals when there is none', () => {
    const html = renderToStaticMarkup(<ImportReport done={dataset({ anomalies: [{ kind: 'bad_tick', time: 60_000, message: 'lonjakan' }], bad_ticks: 1 })} />)
    expect(html).toContain('lonjakan')
    expect(html).not.toContain('tersegel')
  })
})
