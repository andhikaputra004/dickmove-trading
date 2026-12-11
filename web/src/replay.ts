import type { Candle } from './api'

export interface StepResult { cursor: number; candles: Candle[]; at_end: boolean }

export interface ReplayOptions {
  fetchStep: (cursor: number) => Promise<StepResult>
  apply: (step: StepResult) => void
  onChange?: () => void
  onError?: (error: Error) => void
}

/** Play / pause / step state of a replay session. Never lets a late answer leak into another session. */
export class ReplayController {
  cursor: number | null = null
  playing = false
  atEnd = false
  /** steps per second */
  speed = 1
  private session = 0
  /** replay ends here, e.g. at the end of a backtest range; null = end of the data */
  private limit: number | null = null
  private busy = false
  private timer: ReturnType<typeof setTimeout> | undefined

  constructor(private options: ReplayOptions) {}

  start(cursor: number, limit: number | null = null) {
    this.limit = limit
    this.reset(cursor)
  }

  exit() {
    this.limit = null
    this.reset(null)
  }

  /** The chart is about to be rebuilt: stop and forget any answer still on its way. */
  interrupt() {
    this.reset(this.cursor)
  }

  private reset(cursor: number | null) {
    this.session++
    this.busy = false
    this.atEnd = this.reached(cursor)
    this.cursor = cursor
    this.pause()
  }

  private reached(cursor: number | null) {
    return cursor !== null && this.limit !== null && cursor >= this.limit
  }

  async step() {
    if (this.cursor === null || this.busy || this.reached(this.cursor)) return
    const session = this.session
    this.busy = true
    try {
      const result = await this.options.fetchStep(this.cursor)
      if (session !== this.session) return
      this.cursor = result.cursor
      this.atEnd = result.at_end || this.reached(result.cursor)
      this.options.apply(result)
      if (this.atEnd) this.pause()
      else this.options.onChange?.()
    } catch (error) {
      if (session !== this.session) return
      this.pause()
      this.options.onError?.(error as Error)
    } finally {
      if (session === this.session) this.busy = false
    }
  }

  play() {
    if (this.cursor === null || this.playing || this.atEnd) return
    this.playing = true
    this.schedule()
    this.options.onChange?.()
  }

  pause() {
    this.playing = false
    clearTimeout(this.timer)
    this.options.onChange?.()
  }

  private schedule() {
    clearTimeout(this.timer)
    this.timer = setTimeout(async () => {
      await this.step()
      if (this.playing) this.schedule()
    }, 1000 / this.speed)
  }
}
