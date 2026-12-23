import { describe as suite, expect, it } from 'vitest'
import { describe } from '../src/PaperPanel'

suite('paper timeline', () => {
  it('says which arm did what, in the account units', () => {
    expect(describe({ seq: 1, ordinal: 0, kind: 'fill', arm: 'bos', side: 1, price: 110139 })).toBe('B (tunggu BOS): terisi long di 1.10139')
    expect(describe({ seq: 2, ordinal: 0, kind: 'exit', arm: 'control', reason: 'tp', price: 110389, gross: 2500000 })).toBe('C (langsung): keluar (tp) di 1.10389, kotor 2.50')
    expect(describe({ seq: 3, ordinal: 0, kind: 'skip', arm: 'bos', reason: 'warming' })).toContain('tanpa order (warming)')
  })
})
