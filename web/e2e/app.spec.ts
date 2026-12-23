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

/** the TEST symbol defaults to a 100000 contract: at 2000 a 0.1 lot needs far more margin than the capital, so fit it */
async function fitContract(page: Page) {
  await page.getByText('Biaya dan ukuran posisi').click()
  await page.getByLabel('Ukuran kontrak').fill('100')
}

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

test('dragging the chart while picking a replay start does not start the replay', async ({ page }) => {
  await open(page, 'M5')
  const started: string[] = []
  page.on('request', (r) => r.url().includes('/candles') && r.url().includes('until=') && started.push(r.url()))
  await page.getByRole('button', { name: 'Replay', exact: true }).click()
  const box = (await page.getByTestId('chart').boundingBox())!
  await page.mouse.move(box.x + box.width * 0.5, box.y + box.height * 0.4)
  await page.mouse.down()
  await page.mouse.move(box.x + box.width * 0.8, box.y + box.height * 0.4, { steps: 8 })
  await page.mouse.up()
  await page.waitForTimeout(500)
  expect(started).toEqual([])
  await expect(page.getByTestId('cursor')).toHaveCount(0)
  await expect(page.getByRole('button', { name: /Klik candle awal/ })).toBeVisible()
  await expect(page.getByRole('group', { name: 'Konfirmasi replay' })).toHaveCount(0)
  await clickChart(page, 0.5, 0.4) // a still click asks for confirmation first
  const confirm = page.getByRole('group', { name: 'Konfirmasi replay' })
  await expect(confirm).toBeVisible()
  await confirm.getByRole('button', { name: 'Batal' }).click()
  expect(started).toEqual([])
  await clickChart(page, 0.5, 0.4)
  await confirm.getByRole('button', { name: 'Mulai' }).click()
  await expect(page.getByTestId('cursor')).toBeVisible()
})

test('replay can start from a typed date', async ({ page }) => {
  await open(page, 'M5')
  await page.getByLabel('Replay dari tanggal').fill('2024-01-02T12:00')
  await page.getByRole('button', { name: 'Mulai', exact: true }).click()
  await expect(page.getByTestId('cursor')).toContainText('2024-01-02')
})

test('replay hides the future and moves forward', async ({ page }) => {
  await open(page, 'M5')
  await page.getByRole('button', { name: 'Replay', exact: true }).click()
  const request = page.waitForResponse((r) => r.url().includes('/candles') && r.url().includes('until=') && r.url().includes('limit=1000'))
  const unbounded: string[] = []
  page.on('request', (r) => r.url().includes('/candles') && !r.url().includes('until=') && unbounded.push(r.url()))
  await clickChart(page, 0.5, 0.4)
  await page.getByRole('group', { name: 'Konfirmasi replay' }).getByRole('button', { name: 'Mulai' }).click()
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
  await fitContract(page)
  await chooseOption(page, 'Strategi', 'ma_cross')
  await page.getByRole('button', { name: 'Jalankan backtest' }).click()
  await expect(page.getByRole('img', { name: 'Equity' })).toBeVisible()
  expect(Number(await page.getByTestId('Trade').textContent())).toBeGreaterThan(0)
  await page.screenshot({ path: 'test-results/backtest.png' })
})

test('a backtest run can be played back candle by candle', async ({ page }) => {
  await open(page, 'M5')
  await page.getByRole('button', { name: 'Backtest', exact: true }).click()
  await fitContract(page)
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
  await fitContract(page)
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

test('holding Ctrl snaps a drawing to the candle high or low nearest the mouse', async ({ page }) => {
  await page.request.put('/api/drawings/TEST', { data: [] })
  await open(page)
  const box = (await page.getByTestId('chart').boundingBox())!
  const place = async (held: boolean, y: number) => {
    await page.getByRole('button', { name: 'Garis horizontal' }).click()
    if (held) await page.keyboard.down('Control')
    const saved = drawingsSaved(page)
    await page.mouse.move(box.x + box.width * 0.4, box.y + box.height * y, { steps: 3 })
    await page.mouse.click(box.x + box.width * 0.4, box.y + box.height * y)
    await saved
    if (held) await page.keyboard.up('Control')
    return (await savedDrawings(page)).at(-1)!
  }
  const candlesOf = async () => {
    const id = await page.evaluate(() => JSON.parse(localStorage.getItem('dataset')!) as string)
    return (await (await page.request.get('/api/datasets/' + id + '/candles?timeframe=M1&limit=1000')).json()).candles as { timestamp: number; open: number; high: number; low: number; close: number }[]
  }
  const candles = await candlesOf()
  const near = (d: { points: { timestamp: number; value: number }[] }) => {
    const c = candles.find((k) => k.timestamp === d.points[0].timestamp)!
    return Math.min(...[c.open, c.high, c.low, c.close].map((p) => Math.abs(p - d.points[0].value)))
  }
  expect(near(await place(true, 0.2))).toBeLessThan(0.005)
  expect(near(await place(true, 0.8))).toBeLessThan(0.005)
  // Without Ctrl the point stays where the mouse is (the magnet is off).
  expect(near(await place(false, 0.5))).toBeGreaterThan(0.005)
})

test('the floating toolbar draws, can be dragged, and zooms the chart', async ({ page }) => {
  await page.request.put('/api/drawings/TEST', { data: [] })
  await open(page)
  const bar = page.getByRole('toolbar', { name: 'Alat cepat' })
  for (const name of ['Posisi long: klik entry, stop, target', 'Posisi short: klik entry, stop, target', 'Trend line', 'Sinar horizontal', 'Sinar vertikal', 'Parallel channel', 'Ukur (tidak disimpan)', 'Zoom in', 'Zoom out'])
    await expect(bar.getByRole('button', { name })).toBeVisible()

  const before = (await bar.boundingBox())!
  const g = (await bar.locator('.grip').boundingBox())!
  await page.mouse.move(g.x + g.width / 2, g.y + g.height / 2)
  await page.mouse.down()
  await page.mouse.move(g.x + 150, g.y + 120, { steps: 6 })
  await page.mouse.up()
  const after = (await bar.boundingBox())!
  expect(after.x).toBeGreaterThan(before.x + 100)
  expect(after.y).toBeGreaterThan(before.y + 80)
  await page.reload()
  expect(Math.abs((await page.getByRole('toolbar', { name: 'Alat cepat' }).boundingBox())!.x - after.x)).toBeLessThan(2)

  const chart = page.getByTestId('chart')
  const shot = async () => (await chart.screenshot({ mask: [page.getByRole('toolbar', { name: 'Alat cepat' })] })).toString('base64')
  const still = await shot()
  await page.getByRole('toolbar', { name: 'Alat cepat' }).getByRole('button', { name: 'Zoom in' }).click()
  await page.waitForTimeout(400)
  const zoomed = await shot()
  expect(zoomed).not.toBe(still)
  await page.getByRole('toolbar', { name: 'Alat cepat' }).getByRole('button', { name: 'Zoom out' }).click()
  await page.waitForTimeout(400)

  await page.getByRole('toolbar', { name: 'Alat cepat' }).getByRole('button', { name: 'Sinar horizontal' }).click()
  const saved = drawingsSaved(page)
  await clickChart(page, 0.5, 0.6)
  await saved
  const ray = (await savedDrawings(page)).at(-1)!
  expect(ray.name).toBe('rightRay')
  expect(ray.points).toHaveLength(1)
  // The line runs from the click to the right edge only: left of the click the chart is untouched.
  const area = (await chart.boundingBox())!
  const row = (x: number) => page.screenshot({ clip: { x: area.x + area.width * x, y: area.y + area.height * 0.6 - 1, width: 40, height: 3 } })
  await page.mouse.move(area.x + area.width * 0.5, area.y + 5)
  expect((await row(0.7)).equals(await row(0.2))).toBe(false)
})

test('switching timeframe while replay is playing keeps the position and never shows the future', async ({ page }) => {
  await page.request.put('/api/drawings/TEST', { data: [] })
  await open(page, 'M5')
  await page.getByRole('button', { name: 'Replay', exact: true }).click()
  await clickChart(page, 0.3, 0.4)
  await page.getByRole('group', { name: 'Konfirmasi replay' }).getByRole('button', { name: 'Mulai' }).click()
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

test('validation, cost sensitivity and run comparison from the history', async ({ page }) => {
  // on its own it needs data too (the import test above provides it in a full run)
  const known = await (await page.request.get('/api/datasets')).json() as { symbol: string }[]
  if (!known.some((d) => d.symbol === 'TEST')) {
    expect((await page.request.post('/api/datasets', { multipart: { symbol: 'TEST', file: { name: 'test.csv', mimeType: 'text/csv', buffer: Buffer.from(CSV) } } })).ok()).toBe(true)
  }
  await open(page)
  await page.getByRole('button', { name: 'Backtest', exact: true }).click()
  await fitContract(page)
  await chooseOption(page, 'Strategi', 'ma_cross')
  await page.getByRole('button', { name: 'Semua data' }).click()
  const run = async () => {
    const answered = page.waitForResponse((r) => r.url().endsWith('/api/backtests') && r.request().method() === 'POST')
    await page.getByRole('button', { name: 'Jalankan backtest' }).click()
    return (await answered).json()
  }
  await page.getByText('Margin, stop-out dan swap').click()
  await page.getByLabel('Leverage (0 = tanpa batas)').fill('20')
  await page.getByLabel('Swap long / lot / malam').fill('-2.5')
  await page.getByText('Mode riset').click()
  await page.getByLabel('Study ID').fill('e2e-study')
  const first = await run()
  expect(first.config).toMatchObject({ leverage: 20, stop_out_level: 0.5, swap_long: -2.5 })
  expect(first.snapshot.study_id).toBe('e2e-study')
  await expect(page.getByTestId('engine-badge')).toHaveText('ENGINE v3')
  await expect(page.getByTestId('Sharpe (MTM)')).not.toHaveText('')

  await page.getByRole('button', { name: 'Uji Validasi Statistik' }).click()
  await expect(page.getByTestId('DSR')).toBeVisible()
  await expect(page.getByTestId('fan-chart')).toBeVisible()
  await page.getByRole('button', { name: 'Uji Sensitivitas Biaya' }).click()
  await expect(page.getByRole('table', { name: 'Sensitivitas biaya' })).toBeVisible()
  await page.screenshot({ path: 'test-results/validation.png' })

  await chooseOption(page, 'Strategi', 'donchian')
  // the history refresh arrives late: rows must be picked by identity, a position shifts under the click
  await page.route(/\/api\/backtests(\?.*)?$/, async (route) => {
    if (route.request().method() === 'GET') await new Promise((done) => setTimeout(done, 1000))
    await route.continue()
  })
  const second = await run()
  expect(second.id).not.toBe(first.id)
  const pick = (id: string) => page.locator(`tr[data-run="${id}"]`).getByRole('checkbox', { name: /Pilih/ })
  await pick(first.id).click()
  await expect(page.getByRole('button', { name: /Bandingkan \(1\)/ })).toBeDisabled()
  await pick(second.id).click()
  await page.getByRole('button', { name: 'Bandingkan (2)' }).click()
  await expect(page.getByRole('table', { name: 'Perbandingan run' })).toBeVisible()
  await expect(page.getByTestId('overlay')).toBeVisible()
  await page.screenshot({ path: 'test-results/compare.png' })
})

// heavy runs go through background jobs: the UI polls, then fetches the result
const jobResult = (r: { url(): string; request(): { method(): string } }) => /\/api\/jobs\/[^/]+\/result$/.test(r.url()) && r.request().method() === 'GET'

test('walk-forward runs from the backtest panel, shows folds, warns on a short range and offers the CSV', async ({ page }) => {
  await open(page, 'M1')
  await page.getByRole('button', { name: 'Backtest', exact: true }).click()
  await fitContract(page)
  await chooseOption(page, 'Strategi', 'donchian')
  await page.getByRole('button', { name: 'Semua data' }).click()
  await page.getByText('Walk-forward', { exact: true }).click()
  await expect(page.getByText('Belum ada hasil walk-forward.')).toBeVisible()

  // error state: far too many folds for 600 bars with a huge embargo
  await page.getByLabel('Embargo (bar)').fill('900')
  await page.getByRole('button', { name: 'Jalankan walk-forward' }).click()
  await expect(page.getByText('Data terlalu pendek')).toBeVisible()
  expect(errors.splice(0).every((e) => e.includes('400'))).toBe(true) // the browser logs the 400 response

  await page.getByLabel('Embargo (bar)').fill('5')
  await page.getByLabel('Jumlah fold').fill('3')
  const answered = page.waitForResponse(jobResult)
  await page.getByRole('button', { name: 'Jalankan walk-forward' }).click()
  const body = await (await answered).json()
  expect(body.folds).toHaveLength(3)
  await expect(page.getByRole('table', { name: 'Hasil per fold' }).getByTestId('wf-fold-row')).toHaveCount(3)
  await expect(page.getByTestId('wf-chart').or(page.getByTestId('wf-no-sharpe'))).toBeVisible() // a chart, or a note when no fold has a Sharpe
  await expect(page.getByText('Kebocoran batas')).toHaveCount(0)
  const href = await page.getByRole('link', { name: 'Unduh CSV' }).getAttribute('href')
  const csv = await page.request.get(href!)
  expect(csv.status()).toBe(200)
  expect((await csv.text()).split('\n')[0]).toContain('train_sharpe')
})

test('parameter sweep: needs a study, refuses a grid that is too big, records every cell as a trial and shows a heatmap', async ({ page }) => {
  await open(page, 'M1')
  await page.getByRole('button', { name: 'Backtest', exact: true }).click()
  await fitContract(page)
  await chooseOption(page, 'Strategi', 'donchian')
  await page.getByRole('button', { name: 'Semua data' }).click()
  await page.getByText('Parameter sweep', { exact: true }).click()

  // no Study ID yet: the button is off and says why
  await expect(page.getByRole('button', { name: 'Jalankan sweep' })).toBeDisabled()
  await expect(page.getByTestId('sweep-reason')).toContainText('Study ID')
  await page.getByText('Mode riset', { exact: true }).click()
  await page.getByLabel('Study ID').fill('e2e-sweep')

  // 6 x 6 = 36 > 25: refused in the form, and refused by the server too
  await chooseOption(page, 'Parameter sumbu Y', 'exit')
  await page.getByLabel('Nilai X').fill('5, 10, 15, 20, 25, 30')
  await page.getByLabel('Nilai Y').fill('2, 4, 6, 8, 10, 12')
  await expect(page.getByRole('button', { name: 'Jalankan sweep' })).toBeDisabled()
  await expect(page.getByTestId('sweep-reason')).toContainText('melebihi batas 25')
  const refused = await page.request.post('/api/backtests/sweep', {
    data: { dataset_id: (await (await page.request.get('/api/datasets')).json())[0].id, strategy: 'donchian', timeframe: 'M1', study_id: 'e2e-sweep',
      axes: [{ param: 'entry', values: [5, 10, 15, 20, 25, 30] }, { param: 'exit', values: [2, 4, 6, 8, 10, 12] }] },
  })
  expect(refused.status()).toBe(400)
  expect((await refused.json()).detail).toContain('terlalu besar')

  // 3 x 2 = 6 trials
  await page.getByLabel('Nilai X').fill('10, 20, 30')
  await page.getByLabel('Nilai Y').fill('5, 10')
  await expect(page.getByTestId('sweep-size')).toContainText('6 kombinasi')
  const answered = page.waitForResponse(jobResult)
  await page.getByRole('button', { name: 'Jalankan sweep' }).click()
  const body = await (await answered).json()
  expect(body.cells).toHaveLength(6)
  expect(body.n_trials).toBe(6)
  await expect(page.getByRole('table', { name: 'Heatmap sweep' }).getByTestId('sweep-cell')).toHaveCount(6)
  await expect(page.getByTestId('sweep-trials')).toHaveText('6')
  await expect(page.getByTestId('sweep-no-best').or(page.locator('[data-testid="sweep-cell"][data-best="true"]'))).toBeVisible() // Sharpe may be absent on one day of data
  await chooseOption(page, 'Metrik heatmap', 'Net profit')
  await expect(page.locator('[data-testid="sweep-cell"][data-best="true"]')).toHaveCount(1)
  await expect(page.getByTestId('sweep-best-dsr')).toBeVisible()

  // opening a cell shows that run
  await page.getByTestId('sweep-cell').locator('button').first().click()
  await expect(page.getByTestId('engine-badge')).toBeVisible()

  // the same grid again adds no new trials
  const again = page.waitForResponse(jobResult)
  await page.getByRole('button', { name: 'Jalankan sweep' }).click()
  expect((await (await again).json()).n_trials).toBe(6)
  await page.screenshot({ path: 'test-results/sweep.png' })
})

test('a run offers full CSV, JSON and a self-contained HTML report, and the trade table is paged', async ({ page }) => {
  await open(page)
  await page.getByRole('button', { name: 'Backtest', exact: true }).click()
  await fitContract(page)
  await chooseOption(page, 'Strategi', 'ma_cross')
  await page.getByRole('button', { name: 'Semua data' }).click()
  const answered = page.waitForResponse((r) => r.url().endsWith('/api/backtests') && r.request().method() === 'POST')
  await page.getByRole('button', { name: 'Jalankan backtest' }).click()
  const run = await (await answered).json()
  await expect(page.getByTestId('trade-pager')).toContainText(`${run.trades.length} trade`)
  const hrefs: Record<string, string> = {}
  for (const name of ['Unduh trade (CSV)', 'Unduh ekuitas (CSV)', 'Unduh hasil lengkap (JSON)', 'Unduh laporan (HTML)']) {
    hrefs[name] = (await page.getByRole('link', { name }).getAttribute('href'))!
    expect(hrefs[name]).toContain(`/api/runs/${run.id}/`)
  }
  const csv = await (await page.request.get(hrefs['Unduh trade (CSV)'])).text()
  expect(csv.trim().split('\n')).toHaveLength(run.trades.length + 1)
  expect(csv.split('\n')[0]).toContain('swap')
  const body = await (await page.request.get(hrefs['Unduh hasil lengkap (JSON)'])).json()
  expect(body.trades).toHaveLength(run.trades.length)
  const report = await page.request.get(hrefs['Unduh laporan (HTML)'])
  expect(report.headers()['content-security-policy']).toContain("default-src 'none'")
  expect(await report.text()).toContain('Sharpe (MTM)')
})

test('multi-timeframe UI: timeframe param dropdown, HTF badges, batch run with per-row error and open/compare', async ({ page }) => {
  await open(page, 'M1')
  await page.getByRole('button', { name: 'Backtest', exact: true }).click()
  await fitContract(page)
  await chooseOption(page, 'Strategi', 'mtf_trend_pullback')
  await page.getByRole('button', { name: 'Semua data' }).click()

  // Strategy HTF badge reflects default htf param, and htf param uses a Dropdown combobox
  await expect(page.getByTestId('strategy-htf-badge')).toHaveText('MTF · HTF: H4')
  await chooseOption(page, 'htf', 'H1')
  await expect(page.getByTestId('strategy-htf-badge')).toHaveText('MTF · HTF: H1')

  // Open Multi-timeframe panel (default selection: M15, H1, H4 -> M15 and H1 succeed, H4 errors because H4 > H1 HTF)
  await page.getByText('Multi-timeframe', { exact: true }).click()
  await expect(page.getByTestId('mtf-selected')).toContainText('M15, H1, H4')
  const answered = page.waitForResponse(jobResult)
  await page.getByRole('button', { name: 'Jalankan multi-timeframe' }).click()
  const body = await (await answered).json()
  expect(body.succeeded).toBe(2)
  expect(body.failed).toBe(1)

  const table = page.getByRole('table', { name: 'Perbandingan multi-timeframe' })
  await expect(table.getByTestId('mtf-row')).toHaveCount(3)
  await expect(table.getByTestId('mtf-htf-M15')).toHaveText('H1')
  await expect(table.getByTestId('mtf-htf-H1')).toHaveText('H1')
  await expect(table.getByTestId('mtf-row-error')).toContainText('lebih rendah')

  // Clicking "Lihat" opens that run and displays its recorded HTF badge
  await table.getByRole('button', { name: 'Lihat' }).first().click()
  await expect(page.getByTestId('run-htf-badge')).toHaveText('HTF: H1')

  // Clicking "Bandingkan (2)" compares the succeeded runs
  await page.getByTestId('mtf-result').getByRole('button', { name: 'Bandingkan (2)' }).click()
  await expect(page.getByRole('table', { name: 'Perbandingan run' })).toBeVisible()
  await page.screenshot({ path: 'test-results/multi-timeframe.png' })
})
