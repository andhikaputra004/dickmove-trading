export interface DrawingPoint { timestamp?: number | null; value?: number | null }

export interface Drawing {
  id: string
  name: string
  points: DrawingPoint[]
  lock: boolean
  visible: boolean
  styles: Record<string, unknown> | null
  extendData: unknown
}

/**
 * The chart snaps point times to its candles. A point that stayed on the same candle keeps its exact
 * time, so editing on H4 does not throw away the M1 position.
 */
export function keepTimes(before: DrawingPoint[], after: DrawingPoint[], snap: (timestamp: number) => number): DrawingPoint[] {
  if (before.length !== after.length) return after
  return after.map((point, i) => {
    const old = before[i].timestamp
    return old != null && point.timestamp != null && snap(old) === point.timestamp ? { ...point, timestamp: old } : point
  })
}

export const styleFor = (color: string, width: number) => ({
  line: { color, size: width }, polygon: { color: `${color}22`, borderColor: color, borderSize: width },
})

export function styleOf(styles: Drawing['styles']) {
  const line = (styles as ReturnType<typeof styleFor> | null)?.line
  return { color: line?.color ?? '#2962ff', width: line?.size ?? 1 }
}

export function restyled(styles: Drawing['styles'], change: { color?: string; width?: number }) {
  const next = { ...styleOf(styles), ...change }
  return styleFor(next.color, next.width)
}

const LIMIT = 100

/** The drawings of one symbol with undo/redo. A locked drawing only accepts lock/visibility changes. */
export class DrawingHistory {
  private past: Drawing[][] = []
  private future: Drawing[][] = []

  constructor(public items: Drawing[]) {}

  get canUndo() { return this.past.length > 0 }
  get canRedo() { return this.future.length > 0 }

  add(drawing: Drawing) {
    this.commit([...this.items, drawing])
  }

  update(id: string, change: Partial<Drawing>) {
    const current = this.items.find((d) => d.id === id)
    if (!current) return
    if (current.lock && Object.keys(change).some((key) => key !== 'lock' && key !== 'visible')) return
    const next = { ...current, ...change }
    if (JSON.stringify(next) === JSON.stringify(current)) return
    this.commit(this.items.map((d) => (d.id === id ? next : d)))
  }

  remove(id: string) {
    const current = this.items.find((d) => d.id === id)
    if (!current || current.lock) return
    this.commit(this.items.filter((d) => d.id !== id))
  }

  undo() {
    const previous = this.past.pop()
    if (!previous) return
    this.future.push(this.items)
    this.items = previous
  }

  redo() {
    const next = this.future.pop()
    if (!next) return
    this.past.push(this.items)
    this.items = next
  }

  private commit(items: Drawing[]) {
    this.past.push(this.items)
    if (this.past.length > LIMIT) this.past.shift()
    this.future = []
    this.items = items
  }
}

export type Magnet = 'normal' | 'weak_magnet' | 'strong_magnet'

/** Holding the modifier forces a strong magnet; otherwise the toolbar choice applies. */
export const effectiveMagnet = (magnet: Magnet, held: boolean): Magnet => (held ? 'strong_magnet' : magnet)
