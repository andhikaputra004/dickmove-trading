import { expect, test, type Page } from '@playwright/test'
import { chooseOption } from './openui'

// two seeded week-day random walks (synthetic: the holdout here protects nothing real)
const START = Date.UTC(2024, 0, 7, 23, 0)
function csv(seed: number, level: number) {
  let state = seed
  const random = () => (state = (state * 48271) % 2147483647) / 2147483647
  const gauss = () => Math.sqrt(-2 * Math.log(random())) * Math.cos(2 * Math.PI * random())
  const lines = ['time,open,high,low,close,volume']
  let close = level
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

// fx_rate 1: the synthetic symbols are not known pairs, so their quote currency has to be said
async function protocol(page: Page, symbol: string, seed: number) {
  const dataset = await (await page.request.post('/api/datasets', { multipart: { symbol, file: { name: `${symbol}.csv`, mimeType: 'text/csv', buffer: Buffer.from(csv(seed, 2000)) } } })).json()
  const draft = { name: `riset ${symbol}`, hypothesis: 'Menunggu BOS menambah hasil.', dataset_id: dataset.id, tick: 0.01, costs: { spread: 0.2, slippage: 0.05 },
    account: { contract_size: 1, lots: 1, fx_rate: 1 }, folds: { n_folds: 1, train_ratio: 0.5 }, criteria: { replicates: 500, min_fills: 1, block_days: 1 } }
  const made = await (await page.request.post('/api/lab/protocols', { data: draft })).json()
  const frozen = await page.request.post(`/api/lab/protocols/${made.id}/freeze`)
  expect(frozen.ok()).toBe(true)
  return made.id as string
}

test('factors, robustness, portfolio, queue and assistant on synthetic data', async ({ page }) => {
  test.setTimeout(180_000)
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()))
  const first = await protocol(page, 'RESEARCHA', 60)
  await protocol(page, 'RESEARCHB', 91)
  expect((await page.request.post(`/api/lab/protocols/${first}/attempts`, { data: { idempotency_key: 'e2e' } })).ok()).toBe(true)

  await page.goto('/')
  await chooseOption(page, 'Dataset', 'RESEARCHA')
  await page.getByRole('button', { name: 'Lab', exact: true }).click()
  const tabs = page.getByRole('navigation', { name: 'Bagian Lab' })
  const shot = async (testId: string, name: string) => {
    await page.getByTestId(testId).scrollIntoViewIfNeeded()
    await page.screenshot({ path: `test-results/${name}.png` })
  }

  await tabs.getByRole('button', { name: 'Faktor' }).click()
  await page.getByRole('button', { name: 'Hitung faktor' }).click()
  await expect(page.getByTestId('factor-result')).toContainText('IC adalah diagnosis sekunder', { timeout: 60_000 })
  await expect(page.getByTestId('dropped')).toContainText('Dibuang')
  await expect(page.getByTestId('factor-result')).toContainText('CI 95% median (deskriptif)')
  await expect(page.getByTestId('factor-result')).toContainText('belum lolos kalibrasi null')
  if (await page.getByTestId('bucket').count()) await page.getByTestId('bucket').first().click() // a small sample holds the buckets back
  await shot('factor-result', 'research-factors')

  await tabs.getByRole('button', { name: 'Ketahanan' }).click()
  await page.getByRole('button', { name: 'Uji ketahanan' }).click()
  await expect(page.getByTestId('state-badge')).toHaveText('filtered', { timeout: 60_000 })
  await expect(page.getByTestId('fan-chart')).toBeVisible()
  await expect(page.getByTestId('robust-result')).toContainText('p Holm (deskriptif)')
  await expect(page.getByTestId('robust-result').getByTestId('population')).toContainText('dikecualikan')
  await shot('fan-chart', 'research-robustness')

  await tabs.getByRole('button', { name: 'Portofolio' }).click()
  await page.getByText(/riset RESEARCHA · RESEARCHA/).click()
  await page.getByText(/riset RESEARCHB · RESEARCHB/).click()
  await page.getByRole('button', { name: 'Uji portofolio' }).click()
  await expect(page.getByTestId('portfolio-delta')).toContainText('CI 95% (deskriptif)', { timeout: 60_000 })
  await expect(page.getByTestId('portfolio-result').getByTestId('population')).toContainText('rerata semua hari')
  await page.getByTestId('equity-chart').locator('circle').nth(5).click()
  await expect(page.getByTestId('reconciliation')).toContainText('residu')
  await shot('reconciliation', 'research-portfolio')

  await tabs.getByRole('button', { name: 'Antrean' }).click()
  await page.getByText(/riset RESEARCHB · RESEARCHB/).click()
  await page.getByRole('button', { name: 'Periksa manifest' }).click()
  await expect(page.getByTestId('manifest')).toContainText('8 job terburuk')
  await page.getByRole('button', { name: 'Setujui manifest ini' }).click()
  await page.getByRole('button', { name: 'Jalankan antrean' }).click()
  await expect(page.getByTestId('plan-status')).toHaveText('succeeded', { timeout: 60_000 })
  await expect(page.getByTestId('plan-row')).toContainText('keluarga lengkap · belum boleh dipromosikan')
  await shot('plan-row', 'research-queue')

  await tabs.getByRole('button', { name: 'Asisten' }).click()
  await chooseOption(page, 'Induk', /riset RESEARCHA/)
  await page.getByRole('button', { name: 'Buat draf' }).click()
  await expect(page.getByTestId('assist-result')).toContainText('Abstain: tidak ada bukti')
  await page.getByText(/^sample_size ·/).click()
  await page.getByRole('button', { name: 'Buat draf' }).click()
  await expect(page.getByTestId('assist-result')).toBeVisible()
  await shot('assist-result', 'research-assistant')
  expect(errors).toEqual([])
})
