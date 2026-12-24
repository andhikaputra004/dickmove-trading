import { expect, test, type TestInfo } from '@playwright/test'

// Synthetic M1 bid/ask: a seeded random walk on weekdays in 2024 (already past: the protocol is exploration)
const START = Date.UTC(2024, 0, 7, 22, 0)
let state = 60
const random = () => (state = (state * 48271) % 2147483647) / 2147483647

function segments() {
  const lines: string[] = []
  let close = 110_000
  for (let i = 0; i < 26 * 1440; i++) {
    const date = new Date(START + i * 60_000)
    const day = date.getUTCDay(), hour = date.getUTCHours()
    if (day === 6 || (day === 5 && hour >= 22) || (day === 0 && hour < 22)) continue
    const open = close
    close = open + Math.floor(random() * 41) - 20
    const bid = [open, Math.max(open, close) + 5, Math.min(open, close) - 5, close]
    lines.push([date.toISOString().slice(0, 19) + 'Z', ...[...bid, ...bid.map((v) => v + 8)].map((v) => (v / 1e5).toFixed(5))].join(','))
  }
  const head = 'time,bid_open,bid_high,bid_low,bid_close,ask_open,ask_high,ask_low,ask_close\n'
  const half = Math.floor(lines.length / 2)
  return [lines.slice(0, half), lines.slice(half)].map((part) => Buffer.from(head + part.join('\n') + '\n'))
}

// evidence stays in the run's own output folder; the tracked copies are rewritten only on request
const shot = (info: TestInfo, name: string) =>
  process.env.UPDATE_DOCS_SCREENSHOTS === '1' ? `../docs/paper/bukti/${name}` : info.outputPath(name)

test('paper works without a dataset: freeze, import two segments, pause, check replay', async ({ page }, testInfo) => {
  test.setTimeout(120_000)
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()))
  await page.goto('/')
  await page.getByRole('button', { name: 'Paper', exact: true }).click()
  await expect(page.getByText('SIMULASI LOKAL')).toBeVisible()
  await page.getByLabel('Sumber data').fill('fixture sintetis')
  await page.getByLabel('Hak pakai data').fill('buatan sendiri')
  await page.getByLabel('Jendela mulai (UTC)').fill('2024-01-10T00:00')
  await page.getByLabel('Jendela akhir (UTC)').fill('2024-03-01T00:00')
  await page.screenshot({ path: shot(testInfo, '01-freeze.png') })
  await page.getByRole('button', { name: 'Bekukan protokol' }).click()
  await expect(page.getByTestId('paper-digest')).toHaveText(/^[0-9a-f]{64}$/)
  await expect(page.getByText('FROZEN ·', { exact: false }).first()).toBeVisible()

  const [first, second] = segments()
  const input = page.getByLabel('Segmen CSV')
  await input.setInputFiles({ name: 'a.csv', mimeType: 'text/csv', buffer: first })
  await expect(page.getByText('Segmen 1: diterima', { exact: false })).toBeVisible({ timeout: 60_000 })
  await input.setInputFiles({ name: 'b.csv', mimeType: 'text/csv', buffer: second })
  await expect(page.getByText('Segmen 2: diterima', { exact: false })).toBeVisible({ timeout: 60_000 })
  await expect(page.getByTestId('paper-timeline').locator('li').first()).toBeVisible()
  await page.screenshot({ path: shot(testInfo, '02-berjalan.png') })

  // another tab resumes behind this page: the first press is refused, the page reloads, the second one works
  const [attempt] = await (await page.request.get('/api/paper/attempts')).json()
  await page.request.post(`/api/paper/attempts/${attempt.attempt_id}/commands`, { data: { name: 'resume', reason: 'tab lain', expected_seq: attempt.last_seq } })
  await page.getByLabel('Alasan perintah').fill('periksa manual')
  await page.getByRole('button', { name: 'Pause' }).click()
  await expect(page.getByText('Keadaan sudah berubah', { exact: false })).toBeVisible()
  await expect(page.getByText(`${attempt.last_seq + 1} dari ${attempt.last_seq + 1}`)).toBeVisible()
  await page.getByRole('button', { name: 'Pause' }).click()
  await expect(page.getByRole('heading', { name: /^PAUSED/ })).toBeVisible()
  await page.getByRole('button', { name: 'Periksa replay' }).click()
  await expect(page.getByTestId('paper-replay')).toContainText('Replay konsisten: ya', { timeout: 60_000 })
  await expect(page.getByTestId('paper-evidence')).toContainText('tidak (mode deskriptif)')
  await page.getByTestId('paper-replay').scrollIntoViewIfNeeded()
  await page.screenshot({ path: shot(testInfo, '03-replay.png') })
  await page.getByText('D harian berpasangan', { exact: false }).scrollIntoViewIfNeeded()
  await page.screenshot({ path: shot(testInfo, '04-harian.png') })

  await page.reload()
  await page.getByRole('button', { name: 'Paper', exact: true }).click()
  await page.getByRole('button', { name: /· PAUSED/ }).click()
  await expect(page.getByRole('heading', { name: /^PAUSED/ })).toBeVisible()
  expect(errors.filter((e) => !e.includes('409'))).toEqual([])
})
