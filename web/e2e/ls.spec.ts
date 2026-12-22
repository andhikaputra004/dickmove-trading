import { expect, test, type Page } from '@playwright/test'

// One-minute bars whose hours follow the LS atas shape: bahu kiri 100, peak 112, A 99, B 102, close below A.
const HOURS = [[100, 96, 99], [98, 95, 96], [105, 96, 104], [112, 104, 110], [110, 101, 102], [101, 99, 100],
  [101, 99.5, 100.5], [102, 100, 101], [100, 96, 97], [98, 94, 95]]
const START = Date.UTC(2024, 0, 2, 0, 0)
const rows = HOURS.flatMap(([high, low, close], hour) => {
  const from = Math.min(Math.max(hour ? HOURS[hour - 1][2] : close, low), high)
  const path = [from, high, low, close]
  return Array.from({ length: 60 }, (_, m) => {
    const at = (k: number) => { const x = (k / 60) * 3, i = Math.min(2, Math.floor(x)); return path[i] + (path[i + 1] - path[i]) * (x - i) }
    const open = at(m), end = at(m + 1)
    const time = new Date(START + (hour * 60 + m) * 60_000).toISOString().slice(0, 16).replace('T', ' ')
    return [time, open, Math.max(open, end), Math.min(open, end), end, 1].join(',')
  })
})
const CSV = ['time,open,high,low,close,volume', ...rows].join('\n')

const lines = async (page: Page) => (await (await page.request.get('/api/drawings/LSTEST')).json()) as { name: string; points: { value: number; timestamp: number }[] }[]
const answered = (page: Page) => page.waitForResponse((r) => r.url().endsWith('/ls') && r.request().method() === 'POST')

test('garis LS: klik, kotak muncul, geser tetap satu garis datar, tersimpan, hapus', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  const data = await page.request.post('/api/datasets', { multipart: { symbol: 'LSTEST', file: { name: 'ls.csv', mimeType: 'text/csv', buffer: Buffer.from(CSV) } } })
  const { id } = await data.json()
  await page.addInitScript((dataset) => { localStorage.setItem('dataset', JSON.stringify(dataset)); localStorage.setItem('timeframe', '"H1"') }, id)
  await page.goto('/')

  const chart = (await page.getByTestId('chart').boundingBox())!
  const x = chart.x + chart.width * 0.6, y = chart.y + chart.height * 0.45
  await page.getByRole('button', { name: '+ LS atas' }).click()
  const first = answered(page)
  await page.mouse.move(x, y, { steps: 3 })
  await page.mouse.down()
  await page.mouse.up()
  await first
  await expect.poll(async () => (await lines(page)).map((l) => [l.name, l.points.length])).toEqual([['lsUp', 1]])
  const [before] = await lines(page)

  await page.waitForTimeout(400)
  const moved = answered(page)
  await page.mouse.move(x + 60, y, { steps: 3 })
  await page.mouse.down()
  await page.mouse.move(x + 60, y - 80, { steps: 8 })
  await page.mouse.up()
  await moved // boxes are worked out again after a drag
  await expect.poll(async () => (await lines(page))[0].points[0].value).toBeGreaterThan(before.points[0].value)
  expect((await lines(page))[0].points).toHaveLength(1)

  const again = answered(page)
  await page.reload()
  await again // the line survived a restart and is computed again
  await page.getByTitle('Daftar gambar').click()
  await page.getByTestId('drawing-list').getByRole('button', { name: 'Hapus' }).click()
  await expect.poll(async () => (await lines(page)).length).toBe(0)
  expect(errors).toEqual([])
})
