import { useEffect, useState } from 'react'
import { api, type Day } from './api'
import type { ChartController } from './chart'
import type { Drawing } from './drawings'
import { hiddenLines, lsLines, lsShapes, type LsMode, type LsResult, type LsStyle } from './ls'

/** Boxes are never stored: they are worked out again from the lines (and only from what replay has shown). */
export function useLs(controller: ChartController | null, datasetId: string | undefined, drawings: Drawing[],
  day: Day, timeframe: string, cursor: number | null, mode: LsMode,
  style: LsStyle, lookback: number, onError: (e: Error) => void) {
  const lines = lsLines(drawings)
  const rtm = style === 'rtm'
  const extra = rtm ? { ttpk: true, ...(lookback >= 4 && { lookback }) } : {}
  const key = JSON.stringify([datasetId, lines, day.day_tz, day.day_hour, cursor, extra])
  const hidden = hiddenLines(drawings, timeframe, style).join()
  const [answer, setAnswer] = useState<{ key: string; results: LsResult[] }>({ key: '', results: [] })

  useEffect(() => {
    if (!datasetId || !lines.length) { setAnswer({ key, results: [] }); return }
    let stale = false
    api.ls(datasetId, { lines, until: cursor, ...day, ...extra })
      .then((r) => { if (!stale) setAnswer({ key, results: r.lines }) })
      .catch((e) => { if (!stale) onError(e as Error) })
    return () => { stale = true }
  }, [key])

  // an answer for other lines is dropped at once; during a replay the previous step stays until the next one arrives
  useEffect(() => {
    const [dataset] = JSON.parse(answer.key || '[null]') as [string | null]
    controller?.setLs(dataset === datasetId ? lsShapes(lines, answer.results, timeframe, mode, style) : [])
  }, [controller, answer, timeframe, mode, key, style])

  // runs after every redraw of the drawings, which would otherwise show a hidden line again
  useEffect(() => { controller?.hideLines(hidden ? hidden.split(',') : []) }, [controller, hidden, drawings])
}
