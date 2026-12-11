import { useRef, useState } from 'react'
import { IconButton } from './ui'
import { FLOATING, TOOLS } from './overlays'

type Pos = { x: number; y: number }
const KEY = 'floating-toolbar'
const load = (): Pos => {
  try { return JSON.parse(localStorage.getItem(KEY) ?? '') as Pos } catch { return { x: 120, y: 12 } }
}

/** A toolbar that floats over the chart and can be dragged by its grip. */
export function FloatingToolbar({ tool, ready, onPick, onZoom }: { tool: string | null; ready: boolean; onPick: (name: string) => void; onZoom: (scale: number) => void }) {
  const [pos, setPos] = useState<Pos>(load)
  const bar = useRef<HTMLDivElement>(null)
  const drag = useRef<{ dx: number; dy: number } | null>(null)

  const move = (event: React.PointerEvent) => {
    const start = drag.current
    const parent = bar.current?.parentElement
    if (!start || !parent || !bar.current) return
    const area = parent.getBoundingClientRect()
    const x = Math.min(Math.max(0, event.clientX - area.left - start.dx), Math.max(0, area.width - bar.current.offsetWidth))
    const y = Math.min(Math.max(0, event.clientY - area.top - start.dy), Math.max(0, area.height - bar.current.offsetHeight))
    setPos({ x, y })
  }
  const end = () => {
    if (drag.current) localStorage.setItem(KEY, JSON.stringify(pos))
    drag.current = null
  }

  return (
    <div ref={bar} className="floating-tools" role="toolbar" aria-label="Alat cepat" style={{ left: pos.x, top: pos.y }}>
      <span
        className="grip" title="Geser toolbar" aria-hidden="true"
        onPointerDown={(e) => {
          const box = bar.current!.getBoundingClientRect()
          drag.current = { dx: e.clientX - box.left, dy: e.clientY - box.top }
          e.currentTarget.setPointerCapture(e.pointerId)
        }}
        onPointerMove={move} onPointerUp={end} onPointerCancel={end}
      >⋮⋮</span>
      {FLOATING.map((name) => {
        const t = TOOLS.find((x) => x.name === name)!
        return <IconButton key={name} size="small" variant={tool === name ? 'primary' : 'tertiary'} aria-pressed={tool === name} title={t.label} aria-label={t.label} disabled={!ready} icon={t.icon} onClick={() => onPick(name)} />
      })}
      <span className="sep" />
      <IconButton size="small" variant="tertiary" title="Zoom in" aria-label="Zoom in" icon="＋" onClick={() => onZoom(1.25)} />
      <IconButton size="small" variant="tertiary" title="Zoom out" aria-label="Zoom out" icon="－" onClick={() => onZoom(0.8)} />
    </div>
  )
}
