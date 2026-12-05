import { describe, expect, it } from 'vitest'
import { DrawingHistory, keepTimes, restyled, styleFor, styleOf, type Drawing } from '../src/drawings'

const line = (id: string, value = 1): Drawing => ({
  id, name: 'segment', points: [{ timestamp: 1000, value }, { timestamp: 2000, value }], lock: false, visible: true, styles: null, extendData: null,
})

describe('drawing history', () => {
  it('undoes and redoes create, change and delete', () => {
    const history = new DrawingHistory([])
    history.add(line('a'))
    history.update('a', { points: line('a', 5).points })
    history.remove('a')
    expect(history.items).toEqual([])
    history.undo()
    expect(history.items[0].points[0].value).toBe(5)
    history.undo()
    expect(history.items[0].points[0].value).toBe(1)
    history.undo()
    expect(history.items).toEqual([])
    history.redo()
    expect(history.items.map((d) => d.id)).toEqual(['a'])
  })

  it('forgets the redo branch after a new change', () => {
    const history = new DrawingHistory([line('a')])
    history.remove('a')
    history.undo()
    history.add(line('b'))
    expect(history.canRedo).toBe(false)
  })

  it('does not change or move a locked drawing, but can unlock and delete protects it', () => {
    const history = new DrawingHistory([{ ...line('a'), lock: true }])
    history.update('a', { points: line('a', 9).points })
    history.remove('a')
    expect(history.items[0].points[0].value).toBe(1)
    history.update('a', { lock: false })
    history.remove('a')
    expect(history.items).toEqual([])
  })

  it('hides without deleting', () => {
    const history = new DrawingHistory([line('a')])
    history.update('a', { visible: false })
    expect(history.items).toHaveLength(1)
  })

  it('ignores updates that change nothing', () => {
    const history = new DrawingHistory([line('a')])
    history.update('a', { points: line('a').points })
    expect(history.canUndo).toBe(false)
  })
})

describe('editing on a coarser timeframe', () => {
  // an H1 chart: every time snaps to the start of its hour
  const snap = (t: number) => Math.floor(t / 3600) * 3600
  it('keeps the exact time of points that did not move to another candle', () => {
    const before = [{ timestamp: 3660, value: 1 }, { timestamp: 7300, value: 2 }]
    const after = [{ timestamp: 3600, value: 5 }, { timestamp: 14400, value: 2 }]
    expect(keepTimes(before, after, snap)).toEqual([{ timestamp: 3660, value: 5 }, { timestamp: 14400, value: 2 }])
  })
})

describe('drawing style', () => {
  it('changes only what was picked', () => {
    const red = styleFor('#ff0000', 1)
    expect(styleOf(restyled(red, { width: 3 }))).toEqual({ color: '#ff0000', width: 3 })
    expect(styleOf(restyled(red, { color: '#00ff00' }))).toEqual({ color: '#00ff00', width: 1 })
  })
})
