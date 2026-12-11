import { expect, test, type Page } from '@playwright/test'
import { chooseOption } from './openui'

// 600 one-minute bars with a slow wave, so a moving average cross strategy trades.
const START = Date.UTC(2024, 0, 2, 0, 0)
const CSV = ['time,open,high,low,close,volume', ...Array.from({ length: 600 }, (_, i) => {
  const price = (k: number) => 2000 + 20 * Math.sin(k / 30)
  const time = new Date(START + i * 60_000).toISOString().slice(0, 16).replace('T', ' ')
  const open = price(i), close = price(i + 1)
  return [time, open.toFixed(2), (Math.max(open, close) + 0.5).toFixed(2), (Math.min(open, close) - 0.5).toFixed(2), close.toFixed(2), 10].join(',')
})].join('\n')

const errors: string[] = []

test.beforeEach(async ({ page }) => {
  errors.length = 0
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()))
})
test.afterEach(() => expect(errors).toEqual([]))

async function open(page: Page, timeframe = 'M1') {
  const loaded = page.waitForResponse((r) => r.url().includes('/candles') && r.url().includes(`timeframe=${timeframe}`) && r.url().includes('limit=1000'))
  await page.goto('/')
  await page.getByRole('button', { name: timeframe, exact: true }).click()
  await loaded
}

/** timestamp of the newest candle the chart holds */
const lastOnChart = async (page: Page) => Number(await page.getByTestId('chart').getAttribute('data-last'))
const cursorTime = async (page: Page) => Date.parse((await page.getByTestId('cursor').textContent())!.slice(0, 16).replace(' ', 'T') + 'Z')

const drawingsSaved = (page: Page) => page.waitForResponse((r) => r.url().includes('/api/drawings/') && r.request().method() === 'PUT')
const savedDrawings = async (page: Page) => (await page.request.get('/api/drawings/TEST')).json()

async function clickChart(page: Page, x: number, y: number) {
  const box = (await page.getByTestId('chart').boundingBox())!
  await page.mouse.move(box.x + box.width * x, box.y + box.height * y, { steps: 3 })
  await page.mouse.down()
  await page.mouse.up()
  await page.waitForTimeout(350) // the chart treats quick successive clicks as a double click
}

test('import a CSV and see it on the chart', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('button', { name: 'Data', exact: true }).click()
  await page.getByLabel('File CSV').setInputFiles({ name: 'test.csv', mimeType: 'text/csv', buffer: Buffer.from(CSV) })
  await expect(page.getByLabel('Simbol')).toHaveValue('TEST')
  await page.getByRole('button', { name: 'Impor' }).click()
  await expect(page.getByText('600 bar TEST')).toBeVisible()
  await page.getByRole('button', { name: 'Tutup' }).click()
  await expect(page.getByLabel('Dataset')).toContainText('TEST')
  await expect(page.getByTestId('chart').locator('canvas').first()).toBeVisible()
  await page.screenshot({ path: 'test-results/chart.png' })
})

test('import dialog closes on Escape without resetting the tool', async ({ page }) => {
  await open(page)
  await page.getByRole('button', { name: 'Trend line' }).click()
  await page.getByRole('button', { name: 'Data', exact: true }).click()
  await expect(page.getByRole('dialog', { name: 'Data' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog', { name: 'Data' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Trend line' })).toHaveAttribute('aria-pressed', 'true')
})

test('shortcuts ignore open widgets', async ({ page }) => {
  await open(page)
  await page.getByRole('button', { name: 'Trend line' }).click()
  await expect(page.getByRole('button', { name: 'Trend line' })).toHaveAttribute('aria-pressed', 'true')
  await page.getByRole('combobox', { name: 'Dataset', exact: true }).click()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('button', { name: 'Trend line' })).toHaveAttribute('aria-pressed', 'true')
})

test('replay hides the future and moves forward', async ({ page }) => {
  await open(page, 'M5')
  await page.getByRole('button', { name: 'Replay', exact: true }).click()
  const request = page.waitForResponse((r) => r.url().includes('/candles') && r.url().includes('until=') && r.url().includes('limit=1000'))
  const unbounded: string[] = []
  page.on('request', (r) => r.url().includes('/candles') && !r.url().includes('until=') && unbounded.push(r.url()))
  await clickChart(page, 0.5, 0.4)
  const candles = (await (await request).json()).candles
  const cursor = page.getByTestId('cursor')
  const before = await cursor.textContent()
  expect(candles.length).toBeLessThan(120)
  // same timeframe as before: the chart itself must drop everything after the cursor
  await expect.poll(async () => (await lastOnChart(page)) <= (await cursorTime(page))).toBe(true)
  await page.getByRole('button', { name: 'Step' }).click()
  await expect(cursor).not.toHaveText(before!)
  const second = await cursor.textContent()
  await page.getByRole('button', { name: 'Play', exact: true }).click()
  await expect(cursor).not.toHaveText(second!)
  await page.getByRole('button', { name: 'Pause' }).click()
  const switched = page.waitForResponse((r) => r.url().includes('timeframe=H1') && r.url().includes('until=') && r.url().includes('limit=1000'))
  await page.getByRole('button', { name: 'H1', exact: true }).click()
  await switched
  await expect.poll(async () => (await lastOnChart(page)) <= (await cursorTime(page))).toBe(true)
  await page.screenshot({ path: 'test-results/replay.png' })
  expect(unbounded).toEqual([]) // nothing asked for during replay may include the future
  await page.getByRole('button', { name: 'Keluar replay' }).click()
  await expect(page.getByRole('button', { name: 'Replay', exact: true })).toBeVisible()
})

test('jumping to a date shows that part of history', async ({ page }) => {
  await open(page)
  const inView = async () => Number(await page.getByTestId('chart').getAttribute('data-in-view'))
  await expect.poll(inView).toBe(START + 599 * 60_000)
  await page.getByLabel('Ke tanggal').fill('2024-01-02T03:00')
  await expect.poll(async () => Math.abs((await inView()) - (START + 180 * 60_000))).toBeLessThanOrEqual(5 * 60_000)
})

test('drawings survive a reload and can be undone', async ({ page }) => {
  await open(page)
  const list = page.getByTitle('Daftar gambar')
  await page.getByRole('button', { name: 'Trend line' }).click()
  await clickChart(page, 0.3, 0.3)
  let saved = drawingsSaved(page)
  await clickChart(page, 0.6, 0.5)
  await saved
  for (const [name, points] of [['Rectangle', 2], ['Posisi long: klik entry, stop, target', 3], ['Parallel channel', 3], ['Fibonacci retracement', 2], ['Teks', 1], ['Ray', 2], ['Extended line', 2], ['Garis horizontal', 1], ['Garis vertikal', 1]] as const) {
    await page.getByRole('button', { name, exact: true }).click()
    saved = drawingsSaved(page)
    const spots = [[0.2, 0.4], [0.35, 0.55], [0.45, 0.2]]
    for (let i = 0; i < points; i++) await clickChart(page, spots[i][0], spots[i][1])
    await saved
  }
  await page.getByRole('button', { name: 'Brush' }).click()
  const box = (await page.getByTestId('chart').boundingBox())!
  saved = drawingsSaved(page)
  await page.mouse.move(box.x + 300, box.y + 150)
  await page.mouse.down()
  await page.mouse.move(box.x + 420, box.y + 220, { steps: 12 })
  await page.mouse.up()
  await saved
  await page.getByRole('button', { name: 'Ukur (tidak disimpan)' }).click()
  await clickChart(page, 0.7, 0.3)
  await clickChart(page, 0.8, 0.6)

  const before = await savedDrawings(page)
  expect(before).toHaveLength(11)
  expect(before[0].points).toHaveLength(2)
  await page.screenshot({ path: 'test-results/drawings.png' })

  await open(page)
  await expect(list).toHaveText('≡ 11')
  expect(await savedDrawings(page)).toEqual(before)
  for (const timeframe of ['H1', 'M1']) {
    const loaded = page.waitForResponse((r) => r.url().includes(`timeframe=${timeframe}`) && r.url().includes('limit=1000'))
    await page.getByRole('button', { name: timeframe, exact: true }).click()
    await loaded
  }
  await page.waitForTimeout(300)
  expect(await savedDrawings(page)).toEqual(before)
  await page.screenshot({ path: 'test-results/drawings-reload.png' })

  await list.click()
  const rows = page.getByTestId('drawing-list')
  saved = drawingsSaved(page)
  await rows.getByRole('button', { name: 'Hapus' }).first().click()
  await saved
  await expect(list).toHaveText('≡ 10')
  saved = drawingsSaved(page)
  await page.getByRole('button', { name: 'Undo' }).click()
  await saved
  await expect(list).toHaveText('≡ 11')
})

test('chart resizes when the backtest panel toggles', async ({ page }) => {
  await open(page)
  const height = async () => (await page.getByTestId('chart').boundingBox())!.height
  const full = await height()
  await page.getByRole('button', { name: 'Backtest', exact: true }).click()
  await expect.poll(height).toBeLessThan(full - 50)
  await page.getByRole('button', { name: 'Backtest', exact: true }).click()
  await expect.poll(async () => Math.abs((await height()) - full)).toBeLessThan(3)
})

test('run the sample strategy and a Python indicator', async ({ page }) => {
  await open(page)
  await page.getByText('Indikator', { exact: true }).click()
  const computed = page.waitForResponse((r) => r.url().includes('/api/indicators/bollinger'))
  await page.getByLabel('bollinger').check()
  expect((await computed).status()).toBe(200)
  await page.getByText('Indikator', { exact: true }).click()
  await page.getByRole('button', { name: 'Backtest', exact: true }).click()
  await page.getByRole('button', { name: 'Jalankan backtest' }).click()
  await expect(page.getByRole('img', { name: 'Equity' })).toBeVisible()
  expect(Number(await page.getByTestId('Trade').textContent())).toBeGreaterThan(0)
  await page.screenshot({ path: 'test-results/backtest.png' })
})

test('a backtest run can be played back candle by candle', async ({ page }) => {
  await open(page, 'M5')
  await page.getByRole('button', { name: 'Backtest', exact: true }).click()
  await chooseOption(page, 'Strategi', 'donchian')
  await page.getByRole('button', { name: 'Semua data' }).click()
  const answered = page.waitForResponse((r) => r.url().endsWith('/api/backtests') && r.request().method() === 'POST')
  await page.getByRole('button', { name: 'Jalankan backtest' }).click()
  const run = await (await answered).json()
  expect(run.trades.length).toBeGreaterThan(0)

  await page.getByRole('button', { name: 'Putar simulasi' }).click()
  await expect.poll(() => cursorTime(page)).toBe(run.start + 4 * 60_000) // end of the first M5 candle
  await expect.poll(() => lastOnChart(page)).toBe(run.start)
  await expect(page.getByTestId('sim-Trade selesai')).toHaveText('0')
  await page.getByRole('button', { name: 'Step' }).click()
  await expect.poll(() => lastOnChart(page)).toBe(run.start + 5 * 60_000)

  const next = page.getByRole('button', { name: 'Trade berikutnya' })
  await next.click()
  await expect(page.getByTestId('sim-position')).toContainText(run.trades[0].side.toUpperCase())
  await page.screenshot({ path: 'test-results/simulation.png' })
  while (await next.isEnabled()) {
    const before = await cursorTime(page)
    await next.click()
    await expect.poll(() => cursorTime(page)).toBeGreaterThan(before)
  }
  // play out whatever is left after the last trade
  const finished = page.getByText('(selesai)')
  if (!(await finished.isVisible())) {
    await chooseOption(page, 'Kecepatan', '50×/detik')
    await page.getByRole('button', { name: 'Play', exact: true }).click()
  }
  await expect(finished).toBeVisible({ timeout: 20_000 })
  const money = (value: number) => value.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
  await expect(page.getByTestId('sim-Saldo')).toHaveText(money(run.config.capital + run.metrics.net_profit))
  await page.getByRole('button', { name: 'Keluar replay' }).click()
  await expect(page.getByTestId('sim-Saldo')).toHaveCount(0)
})

test('train and test parts are reported side by side with a log of the first trades', async ({ page }) => {
  await open(page, 'M1')
  await page.getByRole('button', { name: 'Backtest', exact: true }).click()
  await chooseOption(page, 'Strategi', 'donchian')
  await page.getByRole('button', { name: 'Semua data' }).click()
  await page.getByLabel('Latih/uji 70/30').check()
  const saved: { part: string; start: number }[] = []
  page.on('response', async (r) => { if (r.url().endsWith('/api/backtests') && r.request().method() === 'POST') saved.push(await r.json()) })
  await page.getByRole('button', { name: 'Jalankan backtest' }).click()
  const compare = page.getByRole('table', { name: 'Latih vs uji' })
  await expect(compare).toBeVisible()
  expect(saved.map((r) => r.part)).toEqual(['train', 'test'])
  expect(saved[1].start).toBe(START + 420 * 60_000) // 70% of 600 one-minute candles
  await expect(compare.getByRole('button', { name: 'Uji' })).toBeVisible()
  await expect(page.getByTestId('train-Trade')).not.toHaveText('')
  const log = page.getByRole('table', { name: 'Log trade pertama' })
  await expect(log.locator('tbody tr').first()).toBeVisible()
  expect(await log.locator('tbody tr').count()).toBeLessThanOrEqual(10)
  await compare.getByRole('button', { name: 'Uji' }).click()
  await expect(page.getByText('data uji', { exact: false })).toBeVisible()
  await page.screenshot({ path: 'test-results/train-test.png' })
})

test('a drawing can be moved, restyled and locked; the magnet snaps to a candle price', async ({ page }) => {
  await page.request.put('/api/drawings/TEST', { data: [] })
  await open(page)
  const box = (await page.getByTestId('chart').boundingBox())!
  const at = (x: number, y: number) => [box.x + box.width * x, box.y + box.height * y] as const
  const drag = async (from: readonly [number, number], to: readonly [number, number]) => {
    await page.mouse.move(...from, { steps: 3 })
    await page.mouse.down()
    await page.mouse.move(...to, { steps: 8 })
    await page.mouse.up()
    await page.waitForTimeout(350)
  }

  await page.getByRole('button', { name: 'Trend line' }).click()
  await clickChart(page, 0.3, 0.3)
  let saved = drawingsSaved(page)
  await clickChart(page, 0.6, 0.3)
  await saved
  const [created] = await savedDrawings(page)

  saved = drawingsSaved(page)
  await drag(at(0.6, 0.3), at(0.7, 0.45)) // drag the second point
  await saved
  const [moved] = await savedDrawings(page)
  expect(moved.points[0]).toEqual(created.points[0])
  expect(moved.points[1].value).toBeLessThan(created.points[1].value)
  expect(moved.points[1].timestamp).toBeGreaterThan(created.points[1].timestamp)

  await clickChart(page, 0.5, 0.375) // select it on the line
  saved = drawingsSaved(page)
  await chooseOption(page, 'Ketebalan', '3')
  await saved
  expect((await savedDrawings(page))[0].styles.line.size).toBe(3)

  await page.getByTitle('Daftar gambar').click()
  saved = drawingsSaved(page)
  await page.getByTestId('drawing-list').getByRole('button', { name: 'Kunci', exact: true }).click()
  await saved
  await page.getByTitle('Daftar gambar').click()
  const [locked] = await savedDrawings(page)
  await drag(at(0.7, 0.45), at(0.7, 0.7))
  expect((await savedDrawings(page))[0].points).toEqual(locked.points)

  await page.getByRole('button', { name: 'Magnet' }).click()
  await page.getByRole('button', { name: 'Magnet' }).click() // strong
  await page.getByRole('button', { name: 'Garis horizontal' }).click()
  saved = drawingsSaved(page)
  await clickChart(page, 0.4, 0.2)
  await saved
  const line = (await savedDrawings(page))[1]
  const { candles } = await (await page.request.get('/api/datasets/' + (await page.evaluate(() => JSON.parse(localStorage.getItem('dataset')!) as string)) + '/candles?timeframe=M1&limit=1000')).json()
  const candle = candles.find((c: { timestamp: number }) => c.timestamp === line.points[0].timestamp)
  const prices = [candle.open, candle.high, candle.low, candle.close]
  expect(Math.min(...prices.map((p) => Math.abs(p - line.points[0].value)))).toBeLessThan(0.005)
})

test('switching timeframe while replay is playing keeps the position and never shows the future', async ({ page }) => {
  await page.request.put('/api/drawings/TEST', { data: [] })
  await open(page, 'M5')
  await page.getByRole('button', { name: 'Replay', exact: true }).click()
  await clickChart(page, 0.3, 0.4)
  await chooseOption(page, 'Kecepatan', '10×/detik')
  await page.getByRole('button', { name: 'Play', exact: true }).click()
  await page.waitForTimeout(450)
  await page.getByRole('button', { name: 'M1', exact: true }).click()
  await page.waitForTimeout(600)
  const position = await cursorTime(page)
  await expect.poll(() => lastOnChart(page)).toBe(position)
  await page.getByRole('button', { name: 'Step' }).click()
  await expect.poll(() => cursorTime(page)).toBe(position + 60_000)
  await expect.poll(() => lastOnChart(page)).toBe(position + 60_000)
})

test('an old drawing makes the chart load history back to it', async ({ page }) => {
  const long = ['time,open,high,low,close,volume', ...Array.from({ length: 3000 }, (_, i) =>
    `${new Date(START + i * 60_000).toISOString().slice(0, 16).replace('T', ' ')},10,11,9,10,1`)].join('\n')
  const imported = await page.request.post('/api/datasets', { multipart: { symbol: 'LONG', file: { name: 'long.csv', mimeType: 'text/csv', buffer: Buffer.from(long) } } })
  const { id } = await imported.json()
  await page.request.put('/api/drawings/LONG', { data: [{ id: 'old', name: 'segment', points: [{ timestamp: START + 60_000, value: 10 }, { timestamp: START + 120_000, value: 11 }] }] })
  await page.addInitScript((dataset) => { localStorage.setItem('dataset', JSON.stringify(dataset)); localStorage.setItem('timeframe', '"M1"') }, id)
  const reached = page.waitForResponse((r) => r.url().includes(`/${id}/candles`) && r.url().includes('since='))
  await page.goto('/')
  const { candles } = await (await reached).json()
  expect(candles[0].timestamp).toBeLessThanOrEqual(START + 60_000)
  await page.request.delete(`/api/datasets/${id}`)
})
