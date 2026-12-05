import { useEffect, useRef, useState } from 'react'
import { api } from './api'
import type { ChartController, DrawingEvents } from './chart'
import { DrawingHistory, type Drawing } from './drawings'

/** Keeps chart overlays, undo history and the saved copy of one symbol's drawings in step. */
export function useDrawings(controller: ChartController | null, symbol: string | undefined, onError: (e: Error) => void) {
  const history = useRef<DrawingHistory | null>(null)
  const owner = useRef('')
  const saving = useRef(Promise.resolve())
  const [, setVersion] = useState(0)
  const [selectedId, setSelected] = useState<string | null>(null)

  const events: DrawingEvents = {
    onDrawn: (drawing) => change((h) => h.add(drawing), false),
    onMoved: (id, points) => change((h) => h.update(id, { points }), false),
    onSelect: setSelected,
  }

  function render() {
    if (history.current) controller?.renderDrawings(history.current.items, events)
  }

  function change(apply: (h: DrawingHistory) => void, redraw = true) {
    const current = history.current
    if (!current) return
    const before = current.items
    apply(current)
    if (redraw) render()
    if (current.items === before) return
    const [name, items] = [owner.current, current.items]
    // saves run one after another so an older list can never overwrite a newer one
    saving.current = saving.current.then(() => api.saveDrawings(name, items)).then(() => {}).catch(onError)
    setVersion((v) => v + 1)
  }

  useEffect(() => {
    history.current = null
    setSelected(null)
    controller?.renderDrawings([], events)
    if (!controller || !symbol) return
    let stale = false
    saving.current.then(() => api.drawings(symbol)).then((items: Drawing[]) => {
      if (stale) return
      owner.current = symbol
      history.current = new DrawingHistory(items)
      render()
      setVersion((v) => v + 1)
    }).catch(onError)
    return () => { stale = true }
  }, [controller, symbol])

  const items = history.current?.items ?? []
  return {
    items,
    selected: items.find((d) => d.id === selectedId) ?? null,
    select: setSelected,
    canUndo: history.current?.canUndo ?? false,
    canRedo: history.current?.canRedo ?? false,
    ready: history.current !== null,
    update: (id: string, patch: Partial<Drawing>) => change((h) => h.update(id, patch)),
    remove: (id: string) => change((h) => h.remove(id)),
    undo: () => change((h) => h.undo()),
    redo: () => change((h) => h.redo()),
  }
}
