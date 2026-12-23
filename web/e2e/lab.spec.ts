import { expect, test } from '@playwright/test'
import { chooseOption } from './openui'

// 100 days of a seeded week-day random walk (synthetic: the holdout here protects nothing real)
const START = Date.UTC(2024, 0, 7, 23, 0)
let state = 60
const random = () => (state = (state * 48271) % 2147483647) / 2147483647
const gauss = () => Math.sqrt(-2 * Math.log(random())) * Math.cos(2 * Math.PI * random())
function csv() {
  const lines = ['time,open,high,low,close,volume']
  let close = 2000
  for (let i = 0; i < 100 * 1440; i++) {
    const date = new Date(START + i * 60_000)
    const day = date.getUTCDay(), hour = date.getUTCHours()
    const open = close
    close = open + gauss() * 0.3 + 25 * (Math.sin((i + 1) / 1500) - Math.sin(i / 1500))
    if (day === 6 || (day === 5 && hour >= 22) || (day === 0 && hour < 22)) continue
    lines.push([date.toISOString().slice(0, 16).replace('T', ' '), open.toFixed(2), (Math.max(open, close) + 0.15).toFixed(2), (Math.min(open, close) - 0.15).toFixed(2), close.toFixed(2), 1].join(','))
  }
  return lines.join('\n')
}

test('draft, freeze, run, inspect a rejected setup and export on synthetic data', async ({ page }) => {
  test.setTimeout(120_000)
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()))
  const uploaded = await page.request.post('/api/datasets', { multipart: { symbol: 'LABSYN', file: { name: 'lab.csv', mimeType: 'text/csv', buffer: Buffer.from(csv()) } } })
  expect(uploaded.ok()).toBe(true)
  await page.goto('/')
  await chooseOption(page, 'Dataset', 'LABSYN')
  await page.getByRole('button', { name: 'Lab', exact: true }).click()
  for (const [label, value] of [['Jumlah fold', '2'], ['Spread (harga)', '0.2'], ['Slippage (harga)', '0.05'], ['Ukuran kontrak', '1'], ['Lot', '1'], ['Min. fill per lengan per fold', '1'], ['Replikasi bootstrap', '500']]) {
    await page.getByLabel(label, { exact: true }).fill(value)
  }
  await page.getByRole('button', { name: 'Simpan & periksa spesifikasi' }).click()
  await expect(page.getByTestId('fold-diagram')).toBeVisible()
  await expect(page.getByTestId('plan')).toContainText('Selisihnya hanya syarat BOS')
  await page.getByTestId('plan').scrollIntoViewIfNeeded()
  await page.screenshot({ path: 'test-results/lab-plan.png' })
  await page.getByRole('button', { name: 'Bekukan' }).click()
  await expect(page.getByTestId('lab-status')).toContainText('Beku')
  const boundary = (await (await page.request.get('/api/lab/protocols')).json())[0].frozen.plan.holdout_start
  await expect.poll(async () => Number(await page.getByTestId('chart').getAttribute('data-last'))).toBeLessThan(boundary)
  await page.getByRole('button', { name: 'Jalankan', exact: true }).click()
  await expect(page.getByTestId('verdict')).toBeVisible({ timeout: 60_000 })
  await expect(page.getByTestId('lab-status')).toContainText('Ditinjau')
  expect(Number(await page.getByTestId('funnel-control-fill').textContent())).toBeGreaterThan(0)
  expect(Number(await page.getByTestId('funnel-bos-fill').textContent())).toBeGreaterThan(0)
  await expect(page.getByTestId('funnel-control-sweep')).toHaveText(await page.getByTestId('funnel-bos-sweep').textContent() as string)
  await page.getByTestId('verdict').scrollIntoViewIfNeeded()
  await page.screenshot({ path: 'test-results/lab-results.png' })

  await chooseOption(page, 'Lengan', 'BOS')
  const rejected = page.getByTestId('opportunity').filter({ hasText: 'tidak terjadi' }).first()
  await rejected.getByRole('button').click()
  await expect(page.getByTestId('evidence')).toContainText('H4 terakhir tutup')
  await expect(page.getByTestId('setup-chart')).toBeVisible()
  await page.getByTestId('setup-chart').scrollIntoViewIfNeeded()
  await page.screenshot({ path: 'test-results/lab-evidence.png' })
  const decided = Date.parse((await page.getByTestId('evidence').textContent())!.match(/Waktu bukti (\d{4}-\d\d-\d\d \d\d:\d\d)/)![1].replace(' ', 'T') + 'Z')

  const attempts = await (await page.request.get('/api/lab/protocols')).json()
  const id = attempts[0].attempts[0].id
  for (const file of ['manifest.json', 'events.csv', 'daily.csv']) expect((await page.request.get(`/api/lab/attempts/${id}/${file}`)).status()).toBe(200)

  await page.getByRole('button', { name: 'Putar di chart' }).click()
  await expect(page.getByTestId('cursor')).toBeVisible()
  const cursor = Date.parse((await page.getByTestId('cursor').textContent())!.slice(0, 16).replace(' ', 'T') + 'Z')
  expect(cursor).toBe(decided - 60_000)
  await page.screenshot({ path: 'test-results/lab-replay.png' })

  // a reload keeps one attempt and shows the same result
  await page.reload()
  await page.getByRole('button', { name: 'Lab', exact: true }).click()
  await page.getByRole('button', { name: /H1 sweep \+ M15 BOS/ }).click()
  await expect(page.getByTestId('verdict')).toBeVisible()
  expect((await (await page.request.get('/api/lab/protocols')).json())[0].attempts).toHaveLength(1)
  await page.getByRole('button', { name: 'Jejak audit' }).click()
  await expect(page.getByTestId('lab-audit-row').filter({ hasText: 'frozen' })).toBeVisible()
  expect(errors).toEqual([])
})

test('a late preview does not land on another draft', async ({ page }) => {
  await page.goto('/')
  await chooseOption(page, 'Dataset', 'LABSYN')
  await page.getByRole('button', { name: 'Lab', exact: true }).click()
  let release = () => {}
  const held = new Promise<void>((resolve) => { release = resolve })
  await page.route('**/preview', async (route) => { await held; await route.fulfill({ json: { symbol: 'LATE', holdout_start: 0, holdout_end: 1, tick: 1, changed: [], family_trials: 0, seen_before: { runs: [], final_evaluations: [] }, suggested_contract_size: null } }) })
  const asked = page.waitForRequest((r) => r.url().endsWith('/preview'))
  await page.getByRole('button', { name: 'Simpan & periksa spesifikasi' }).click()
  await asked
  await page.getByLabel('Lot', { exact: true }).fill('7')
  await page.getByRole('button', { name: 'Draf baru' }).click()
  await expect(page.getByLabel('Lot', { exact: true })).toHaveValue('0.1')
  const answered = page.waitForResponse((r) => r.url().endsWith('/preview'))
  release()
  await answered
  await page.waitForTimeout(300)
  await expect(page.getByTestId('plan')).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Bekukan' })).toHaveCount(0)
})
