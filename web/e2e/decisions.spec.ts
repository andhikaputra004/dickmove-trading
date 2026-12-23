import { expect, test, type Page } from '@playwright/test'
import { chooseOption } from './openui'

const START = Date.UTC(2024, 0, 2, 0, 0)
const price = (k: number) => 2000 + 40 * Math.sin(k / 3600) + 6 * Math.sin(k / 180) + 0.002 * k
const CSV = ['time,open,high,low,close,volume', ...Array.from({ length: 12_000 }, (_, i) => {
  const time = new Date(START + i * 60_000).toISOString().slice(0, 16).replace('T', ' ')
  const open = price(i), close = price(i + 1)
  return [time, open.toFixed(3), (Math.max(open, close) + 0.8).toFixed(3), (Math.min(open, close) - 0.8).toFixed(3), close.toFixed(3), 1].join(',')
})].join('\n')

async function loggedRun(page: Page, symbol: string) {
  const uploaded = await page.request.post('/api/datasets', {
    multipart: { symbol, file: { name: `${symbol}.csv`, mimeType: 'text/csv', buffer: Buffer.from(CSV) } },
  })
  expect(uploaded.ok()).toBe(true)
  await page.goto('/')
  await chooseOption(page, 'Dataset', symbol)
  await page.getByRole('button', { name: 'M5', exact: true }).click()
  await page.getByRole('button', { name: 'Backtest', exact: true }).click()
  await chooseOption(page, 'Strategi', 'mtf_trend_pullback')
  await page.getByRole('button', { name: 'Semua data' }).click()
  await page.getByText('Biaya dan ukuran posisi').click()
  await page.getByLabel('Ukuran kontrak').fill('100')
  await page.getByText('Catat keputusan').click()
  await page.getByRole('button', { name: 'Jalankan backtest' }).click()
  await page.getByRole('tab', { name: 'Diagnosis' }).click()
  await expect(page.getByTestId('funnel-setups')).toHaveText(/^[1-9]\d*$/)
}

test('a logged run shows the funnel and replays from a decision candle', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()))
  await loggedRun(page, 'DECIDE')
  await chooseOption(page, 'Alasan', await signalOption(page))
  const row = page.getByTestId('decision-row').first()
  await expect(row).toContainText('Sinyal masuk')
  await row.getByRole('button').first().click()
  await expect(page.getByTestId('decision-evidence')).toContainText('MA cepat HTF')
  await page.screenshot({ path: 'test-results/decisions.png' })
  const decided = await page.getByTestId('decision-evidence').textContent()
  const decision = Date.parse(decided!.match(/Waktu keputusan \(UTC\)\s*(\d{4}-\d\d-\d\d \d\d:\d\d)/)![1].replace(' ', 'T') + 'Z')
  await page.getByRole('button', { name: 'Putar dari candle ini' }).click()
  await expect(page.getByTestId('cursor')).toBeVisible()
  const cursor = Date.parse((await page.getByTestId('cursor').textContent())!.slice(0, 16).replace(' ', 'T') + 'Z')
  expect(cursor).toBe(decision - 60_000)
  await expect.poll(async () => Number(await page.getByTestId('chart').getAttribute('data-last'))).toBe(decision - 5 * 60_000)
  await page.screenshot({ path: 'test-results/decisions-replay.png' })
  expect(errors).toEqual([])
})

async function signalOption(page: Page) {
  await page.getByRole('combobox', { name: 'Alasan', exact: true }).click()
  const text = (await page.getByRole('option', { name: /^Sinyal masuk/ }).textContent())!.trim()
  await page.keyboard.press('Escape')
  return text
}

test('a late next page does not leak into another filter', async ({ page }) => {
  await loggedRun(page, 'LATE')
  let release = () => {}
  const held = new Promise<void>((resolve) => { release = resolve })
  await page.route('**/decisions?after=*', async (route) => { await held; await route.continue() })
  await page.getByRole('button', { name: 'Muat lagi' }).click()
  await chooseOption(page, 'Alasan', await signalOption(page))
  await expect(page.getByTestId('decision-row').first()).toContainText('Sinyal masuk')
  const rows = await page.getByTestId('decision-row').count()
  const more = await page.getByRole('button', { name: 'Muat lagi' }).count()
  const late = page.waitForResponse((r) => r.url().includes('after=') && !r.url().includes('code='))
  release()
  await late
  await page.waitForTimeout(300)
  await expect(page.getByTestId('decision-row')).toHaveCount(rows)
  await expect(page.getByRole('button', { name: 'Muat lagi' })).toHaveCount(more)
})

test('a period sealed after loading removes the shown evidence', async ({ page }) => {
  await loggedRun(page, 'SEALED')
  await page.getByTestId('decision-row').first().getByRole('button').first().click()
  await page.route('**/decisions/summary', (route) => route.fulfill({ status: 403, contentType: 'application/json', body: '{"detail":"disegel"}' }))
  await page.route('**/replay/step*', (route) => route.fulfill({ status: 403, contentType: 'application/json', body: '{"detail":"disegel"}' }))
  await page.getByRole('button', { name: 'Putar dari candle ini' }).click()
  await expect(page.getByTestId('decision-evidence')).toHaveCount(0)
  await expect(page.getByTestId('funnel-setups')).toHaveCount(0)
  await expect(page.getByTestId('cursor')).toHaveCount(0)
})
