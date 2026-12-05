import { useEffect, useRef, useState } from 'react'
import { api, type Day, type ScriptInfo } from './api'
import type { ChartController, View } from './chart'

export interface ActiveScript { name: string; params: Record<string, unknown> }

/** Python indicators on the chart. Recomputed (one request at a time) whenever the loaded candles change. */
export function useScriptIndicators(controller: ChartController | null, view: React.RefObject<(View & Day) | null>) {
  const [available, setAvailable] = useState<ScriptInfo[]>([])
  const [active, setActive] = useState<ActiveScript[]>([])
  const [error, setError] = useState('')
  const activeRef = useRef(active)
  activeRef.current = active
  const running = useRef(false)
  const again = useRef(false)

  async function refresh() {
    if (running.current) { again.current = true; return }
    running.current = true
    do {
      again.current = false
      for (const script of activeRef.current) {
        const current = view.current
        const range = controller?.range()
        if (!controller || !current || !range) break
        try {
          const result = await api.indicator(script.name, {
            dataset_id: current.datasetId, timeframe: current.timeframe, params: script.params, day_tz: current.day_tz,
            day_hour: current.day_hour, start: range.first, end: range.last, until: current.cursor,
          })
          // a new view object exists for every reload (including entering replay), so older answers are dropped
          const stillWanted = activeRef.current.includes(script) && view.current === current
          if (stillWanted) { controller.setScript(script.name, result); setError('') }
        } catch (e) { setError(`${script.name}: ${(e as Error).message}`) }
      }
    } while (again.current)
    running.current = false
  }

  useEffect(() => { void refresh() }, [active])

  const reload = () => api.scripts('indicators').then(setAvailable).catch((e: Error) => setError(e.message))
  useEffect(() => { void reload() }, [])

  return {
    available, active, error, refresh, reload,
    add: (info: ScriptInfo) => setActive((list) => [...list.filter((s) => s.name !== info.name), { name: info.name, params: { ...info.params } }]),
    remove: (name: string) => { controller?.removeScript(name); setActive((list) => list.filter((s) => s.name !== name)); setError('') },
    setParams: (name: string, params: Record<string, unknown>) => setActive((list) => list.map((s) => (s.name === name ? { name, params } : s))),
  }
}
