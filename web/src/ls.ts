import type { Drawing } from './drawings'
import { TIMEFRAMES } from './chart'

export type LsMode = 'all' | 'ends' | 'main'
export const LS_MODES: { value: LsMode; label: string }[] = [
  { value: 'all', label: 'LS: semua' },
  { value: 'ends', label: 'LS: utama + terkecil' },
  { value: 'main', label: 'LS: utama saja' },
]
export type LsStyle = 'zona' | 'rtm'
export const LS_STYLES: { value: LsStyle; label: string }[] = [
  { value: 'zona', label: 'Gaya: 6 Zona' },
  { value: 'rtm', label: 'Gaya: RTM Zones' },
]
export const RTM_MODES: { value: LsMode; label: string }[] = [
  { value: 'all', label: 'Semua TTPK' },
  { value: 'ends', label: 'Main Kink + TTPK terkecil' },
  { value: 'main', label: 'Main Kink saja' },
]
export const LS_LINES: Record<string, 'up' | 'down'> = { lsUp: 'up', lsDown: 'down' }

export interface LsLine { id: string; level: number; time: number; direction: 'up' | 'down'; timeframe: string }
export interface LsBox { timeframe: string; top: number; bottom: number; time: number; break_time: number }
export interface LsResult { id: string; boxes: LsBox[]; status: 'untouched' | 'touched' | 'ignored' | null; message: string | null }

/** One thing to draw: a box from `time` to the right edge, or (without `bottom`) a note on the line. */
export interface LsShape { time: number; top: number; bottom: number | null; text: string; color: string; ignored: boolean; main: boolean; thick?: boolean }

const COLORS = { up: '#ef5350', down: '#26a69a' }
const RTM_COLORS = { up: '#ef5350', down: '#2962ff' }
const TTPK = '#ffb300'
const STATUS = { untouched: '', touched: ' · sudah disentuh', ignored: ' · ignored' }

/** The lines the server computes: visible LS drawings with a complete point. */
export function lsLines(drawings: Drawing[]): LsLine[] {
  return drawings.flatMap((d) => {
    const direction = LS_LINES[d.name]
    const point = d.points[0]
    const timeframe = (d.extendData as { timeframe?: string } | null)?.timeframe
    if (!direction || !d.visible || point?.timestamp == null || point.value == null || !timeframe) return []
    return [{ id: d.id, level: point.value, time: point.timestamp, direction, timeframe }]
  })
}

/** RTM Zones hides the line, not only the zone, on timeframes above the one it was drawn on. */
export function hiddenLines(drawings: Drawing[], chart: string, style: LsStyle): string[] {
  if (style !== 'rtm') return []
  return lsLines(drawings).filter((l) => TIMEFRAMES[chart].seconds > TIMEFRAMES[l.timeframe].seconds).map((l) => l.id)
}

/** A box belongs to its timeframe and every lower one; the main box to the line's timeframe and lower. */
export function lsShapes(lines: LsLine[], results: LsResult[], chart: string, mode: LsMode, style: LsStyle = 'zona'): LsShape[] {
  const seconds = TIMEFRAMES[chart].seconds
  return results.flatMap((result): LsShape[] => {
    const line = lines.find((l) => l.id === result.id)
    if (!line) return []
    const rtm = style === 'rtm'
    if (rtm && seconds > TIMEFRAMES[line.timeframe].seconds) return []
    const color = (rtm ? RTM_COLORS : COLORS)[line.direction]
    if (!result.boxes.length) return [{ time: line.time, top: line.level, bottom: null, text: result.message ?? '', color, ignored: false, main: true }]
    const ignored = result.status === 'ignored'
    return result.boxes.flatMap((box, i): LsShape[] => {
      const main = i === 0
      if (mode === 'main' && !main) return []
      if (mode === 'ends' && !main && i !== result.boxes.length - 1) return []
      // RTM: TTPK bands stay with their Main Kink. 6 Zona: a small box belongs to its own timeframe and below.
      if (!rtm && seconds > TIMEFRAMES[main ? line.timeframe : box.timeframe].seconds) return []
      const status = STATUS[result.status ?? 'untouched']
      const title = rtm ? `Main Kink ${box.timeframe} · ${result.boxes.length - 1} TTPK` : `LS ${line.direction === 'up' ? 'atas' : 'bawah'} ${box.timeframe}`
      const name = main ? `${title}${status}` : rtm ? `TTPK ${box.timeframe}` : box.timeframe
      return [{ time: box.time, top: box.top, bottom: box.bottom, text: name, color: rtm && !main ? TTPK : color, ignored, main, thick: rtm && main }]
    })
  })
}
