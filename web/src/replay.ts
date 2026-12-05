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
  private busy = false
  private timer: ReturnType<typeof setTimeout> | undefined

  constructor(private options: ReplayOptions) {}

  start(cursor: number) {
    this.reset(cursor)
  }

  exit() {
    this.reset(null)
  }

  /** The chart is about to be rebuilt: stop and forget any answer still on its way. */
  interrupt() {
    this.reset(this.cursor)
  }

  private reset(cursor: number | null) {
    this.session++
    this.busy = false
    this.atEnd = false
    this.cursor = cursor
    this.pause()
  }

  async step() {
    if (this.cursor === null || this.busy) return
    const session = this.session
    this.busy = true
    try {
      const result = await this.options.fetchStep(this.cursor)
      if (session !== this.session) return
      this.cursor = result.cursor
      this.atEnd = result.at_end
      this.options.apply(result)
      if (result.at_end) this.pause()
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
