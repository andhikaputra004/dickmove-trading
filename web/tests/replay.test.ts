import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ReplayController, type StepResult } from '../src/replay'

const result = (cursor: number, atEnd = false): StepResult => ({ cursor, candles: [], at_end: atEnd })

describe('replay controller', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  const make = (endAt = 100) => {
    const calls: number[] = []
    const applied: number[] = []
    const controller = new ReplayController({
      fetchStep: async (cursor) => { calls.push(cursor); return result(cursor + 1, cursor + 1 >= endAt) },
      apply: (step) => applied.push(step.cursor),
    })
    return { controller, calls, applied }
  }

  it('steps once from the cursor', async () => {
    const { controller, applied } = make()
    controller.start(10)
    await controller.step()
    expect(controller.cursor).toBe(11)
    expect(applied).toEqual([11])
  })

  it('plays at the chosen speed until paused', async () => {
    const { controller } = make()
    controller.start(0)
    controller.speed = 2
    controller.play()
    await vi.advanceTimersByTimeAsync(1600)
    controller.pause()
    await vi.advanceTimersByTimeAsync(5000)
    expect(controller.cursor).toBe(3)
    expect(controller.playing).toBe(false)
  })

  it('stops playing at the end of the data', async () => {
    const { controller } = make(2)
    controller.start(0)
    controller.speed = 10
    controller.play()
    await vi.advanceTimersByTimeAsync(2000)
    expect(controller.cursor).toBe(2)
    expect(controller.playing).toBe(false)
  })

  it('ignores a step that answers after replay was left', async () => {
    let answer: (step: StepResult) => void = () => {}
    const applied: number[] = []
    const controller = new ReplayController({
      fetchStep: () => new Promise((resolve) => { answer = resolve }),
      apply: (step) => applied.push(step.cursor),
    })
    controller.start(5)
    const pending = controller.step()
    controller.exit()
    answer(result(6))
    await pending
    expect(controller.cursor).toBeNull()
    expect(applied).toEqual([])
  })

  it('does not run two steps at the same time', async () => {
    let requests = 0
    const controller = new ReplayController({ fetchStep: () => { requests++; return new Promise(() => {}) }, apply: () => {} })
    controller.start(0)
    void controller.step()
    void controller.step()
    expect(requests).toBe(1)
  })

  it('pauses and reports when a step fails', async () => {
    const errors: string[] = []
    const controller = new ReplayController({
      fetchStep: async () => { throw new Error('server mati') }, apply: () => {}, onError: (e) => errors.push(e.message),
    })
    controller.start(0)
    controller.play()
    await vi.advanceTimersByTimeAsync(2000)
    expect(controller.playing).toBe(false)
    expect(errors).toEqual(['server mati'])
  })
})

describe('replay interrupted by a chart change', () => {
  it('drops the answer in flight, pauses, keeps the position and can step again', async () => {
    const answers: ((step: StepResult) => void)[] = []
    const applied: number[] = []
    const controller = new ReplayController({
      fetchStep: () => new Promise((resolve) => answers.push(resolve)), apply: (step) => applied.push(step.cursor),
    })
    controller.start(5)
    controller.play()
    const old = controller.step()
    controller.interrupt()
    answers[0](result(6))
    await old
    expect([controller.cursor, controller.playing, applied]).toEqual([5, false, []])
    const next = controller.step()
    answers[1](result(7))
    await next
    expect(applied).toEqual([7])
  })
})

describe('replay with a limit', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  const make = () => new ReplayController({ fetchStep: async (cursor) => result(cursor + 1), apply: () => {} })

  it('pauses at the limit and stays ended after a chart change', async () => {
    const controller = make()
    controller.start(0, 3)
    controller.speed = 10
    controller.play()
    await vi.advanceTimersByTimeAsync(2000)
    expect([controller.cursor, controller.playing, controller.atEnd]).toEqual([3, false, true])
    controller.interrupt()
    expect(controller.atEnd).toBe(true)
  })

  it('forgets the limit when replay is left', async () => {
    const controller = make()
    controller.start(0, 1)
    controller.exit()
    controller.start(5)
    await controller.step()
    expect(controller.atEnd).toBe(false)
  })
})
