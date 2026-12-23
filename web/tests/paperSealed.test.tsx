import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { SealedAttempt } from '../src/PaperPanel'

describe('a paper attempt under a seal', () => {
  it('says why, and shows no figure in place of the hidden ones', () => {
    const html = renderToStaticMarkup(<SealedAttempt note="Periode final disegel: hasil attempt ini disembunyikan." />)
    expect(html).toContain('TERSEGEL')
    expect(html).toContain('hasil attempt ini disembunyikan')
    expect(html).not.toContain('Input diproses')
    expect(html).not.toContain('Segmen CSV')
  })
})
