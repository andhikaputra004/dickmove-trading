import { expect, test, type Page } from '@playwright/test'

// Headless GUI test of the whole diagnosis flow (synthetic data, seeded by seed_diag.py).
// Screenshots go to test-results/diagnosis/ as evidence. Run: npx playwright test -c playwright.diag.config.ts
const SHOT = 'test-results/diagnosis/'
const errors: string[] = []

test.beforeEach(async ({ page }) => {
  errors.length = 0
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (m) => m.type() === 'error' && !/403|409|Failed to load resource/.test(m.text()) && errors.push(m.text()))
})
test.afterEach(() => expect(errors).toEqual([]))

async function ready(page: Page) {
  await page.goto('/')
  await page.getByRole('button', { name: 'M15', exact: true }).click()
  await page.getByRole('button', { name: 'Backtest', exact: true }).click()
  await expect(page.getByRole('heading', { name: /Backtest XAUUSD M15/ })).toBeVisible()
}

async function newRun(page: Page) {
  await page.getByText('Biaya dan ukuran posisi').click()
  await page.getByLabel('Ukuran kontrak').fill('100')
  await page.getByLabel('Lot', { exact: false }).first().fill('0.1')
  await page.getByRole('button', { name: 'Jalankan backtest' }).click()
  await expect(page.getByRole('tab', { name: 'Diagnosis' })).toBeVisible({ timeout: 60_000 })
}

test('run baru -> Diagnosis, replay SL, entry/exit, temuan, ekspor; run lama; seleksi', async ({ page }) => {
  await ready(page)
  await page.screenshot({ path: SHOT + '01-panel-backtest.png' })

  // 1. a new run
  await newRun(page)
  await page.screenshot({ path: SHOT + '02-run-baru-hasil.png' })

  // 2. Diagnosis: groups and the link to the trades
  await page.getByRole('tab', { name: 'Diagnosis' }).click()
  const diagnosis = page.getByTestId('diagnosis')
  await expect(diagnosis).toBeVisible({ timeout: 30_000 })
  await expect(diagnosis).toContainText('rekonsiliasi cocok')
  for (const name of ['Sesi', 'Hari', 'Jam', 'Arah', 'Tren / range', 'Volatilitas', 'Tren HTF']) await expect(diagnosis.getByText(name, { exact: true }).first()).toBeVisible()
  await diagnosis.getByText('Arah', { exact: true }).first().click()
  await page.getByRole('button', { name: 'Lihat trade' }).first().click()
  const group = page.getByRole('region', { name: 'Trade kelompok' })
  await expect(group).toBeVisible()
  const rows = await group.getByRole('row').count()
  expect(rows).toBeGreaterThan(1)
  await page.screenshot({ path: SHOT + '03-diagnosis-grup.png', fullPage: true })
  const before = await page.getByTestId('chart').getAttribute('data-last')
  await group.getByRole('row').nth(1).click()   // a trade of the group: jump to it on the chart
  await page.waitForTimeout(800)
  await page.screenshot({ path: SHOT + '04-diagnosis-lompat-ke-trade.png' })
  expect(before).not.toBeNull()

  // 3. replay after SL
  const replay = page.getByRole('region', { name: 'Replay setelah SL' })
  await replay.scrollIntoViewIfNeeded()
  await replay.getByRole('button', { name: 'Replay', exact: true }).click()
  await expect(replay.getByRole('table', { name: 'Kategori replay' })).toBeVisible({ timeout: 30_000 })
  await page.screenshot({ path: SHOT + '05-replay-sl.png' })

  // 4. entry / exit
  const entry = page.getByRole('region', { name: 'Entry dan exit' })
  await expect(entry.getByRole('table', { name: 'Bruto ke neto' })).toBeVisible({ timeout: 30_000 })
  await entry.getByRole('button', { name: /stress biaya/ }).click()
  await expect(entry.getByText(/stress|mesin/i).first()).toBeVisible()
  await entry.getByRole('button', { name: 'Simulasikan variasi entry' }).click()
  await expect(entry.getByRole('table', { name: 'Variasi entry' })).toBeVisible({ timeout: 90_000 })
  await entry.scrollIntoViewIfNeeded()
  await page.screenshot({ path: SHOT + '06-entry-exit.png' })

  // 5. findings and one experiment
  const findings = page.getByRole('region', { name: 'Temuan dan eksperimen' })
  await expect(findings.getByTestId('finding').first()).toBeVisible({ timeout: 30_000 })
  await findings.scrollIntoViewIfNeeded()
  const test = findings.getByRole('button', { name: /Uji hipotesis/ }).first()
  await test.click()
  await expect(page.getByTestId('experiment-row').first()).toBeVisible({ timeout: 90_000 })
  await page.screenshot({ path: SHOT + '07-temuan-eksperimen.png' })

  // 6. exports
  await page.getByRole('tab', { name: 'Hasil' }).click()
  const links = page.getByLabel('Ekspor run').getByRole('link')
  await expect(links).toHaveCount(4)
  for (const link of await links.all()) {
    const response = await page.request.get((await link.getAttribute('href'))!)
    expect(response.status(), await link.textContent()).toBe(200)
  }
  const csv = await (await page.request.get((await links.first().getAttribute('href'))!)).text()
  expect(csv.split('\n')[0]).toContain('mfe_r')
  await page.screenshot({ path: SHOT + '08-ekspor.png' })
  for (const path of ['diagnosis.csv', 'replay-sl.csv']) {
    const id = /runs\/([a-f0-9]+)\//.exec((await links.first().getAttribute('href'))!)![1]
    expect((await page.request.get(`/api/runs/${id}/${path}`)).status()).toBe(200)
  }

  // 7. the old run (no capture data): marked incomplete, nothing crashes
  await page.getByRole('button', { name: /diag_e2e XAUUSD M15/ }).last().click()
  await expect(page.getByTestId('capture-badge')).toContainText('tidak lengkap')
  await page.screenshot({ path: SHOT + '09-run-lama-hasil.png', fullPage: true })
  await page.getByRole('tab', { name: 'Diagnosis' }).click()
  await expect(page.getByText(/data capture|dibuat sebelum|tidak lengkap/i).first()).toBeVisible({ timeout: 20_000 })
  await page.screenshot({ path: SHOT + '10-run-lama-diagnosis.png' })
  await page.getByRole('tab', { name: 'Hasil' }).click()
  const oldLinks = page.getByLabel('Ekspor run').getByRole('link')
  expect((await page.request.get((await oldLinks.first().getAttribute('href'))!)).status()).toBe(200)

  // 8. selection: create (criteria first), run, lock, one final evaluation
  await page.getByText('Seleksi kandidat (walk-forward + kunci)').click()
  await page.getByLabel('Parameter grid').fill('every')
  await page.getByLabel('Nilai grid').fill('5,7,9')
  await page.getByLabel('Fold', { exact: true }).fill('2')
  await page.getByLabel('Min. trade uji').fill('5')
  await page.screenshot({ path: SHOT + '11-seleksi-form.png', fullPage: true })
  await page.getByRole('button', { name: /Buat study/ }).click()
  const study = page.getByTestId('study')
  await expect(study).toContainText('Dibuat', { timeout: 20_000 })
  await expect(study).toContainText('Run lama sudah menyentuh periode final')
  await expect(study.getByTestId('final-sealed')).toBeVisible()
  await page.screenshot({ path: SHOT + '12-seleksi-dibuat-segel.png', fullPage: true })
  await study.getByRole('button', { name: 'Jalankan study' }).click()
  await expect(study.getByTestId('ranking')).toBeVisible({ timeout: 120_000 })
  await expect(study.getByTestId('overfitting')).toBeVisible()
  await expect(study).not.toContainText('Hasil final')
  await page.screenshot({ path: SHOT + '13-seleksi-ranking.png', fullPage: true })
  await study.getByRole('button', { name: 'Kunci' }).first().click()
  await expect(study).toContainText('Dikunci', { timeout: 20_000 })
  await page.screenshot({ path: SHOT + '14-seleksi-dikunci.png', fullPage: true })
  const id = (await study.getByRole('heading', { level: 4 }).first().textContent())!.match(/Study (\w+)/)![1]
  await study.getByRole('button', { name: /Evaluasi final/ }).click()
  await expect(study.getByTestId('final')).toBeVisible({ timeout: 60_000 })
  await page.screenshot({ path: SHOT + '15-seleksi-final.png', fullPage: true })
  const second = await page.request.post(`/api/selection/${id}/evaluate-final`)
  expect(second.status()).toBe(409)
  await expect(study.getByRole('button', { name: /Evaluasi final/ })).toHaveCount(0)
  await study.getByRole('button', { name: 'Tampilkan jejak audit' }).click()
  await expect(page.getByTestId('audit-row').first()).toBeVisible()
  await page.screenshot({ path: SHOT + '16-seleksi-audit.png', fullPage: true })
})
