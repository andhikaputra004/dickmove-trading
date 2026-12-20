import { defineConfig } from '@playwright/test'
import { mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

// Headless GUI test of the diagnosis flow on a throwaway, seeded data folder (synthetic data only).
// PYTHON points at a venv with the server requirements; PORT defaults to 8791.
const data = process.env.E2E_DATA_DIR ?? mkdtempSync(join(tmpdir(), 'trading-diag-'))
const root = resolve(import.meta.dirname, '..')
const python = process.env.PYTHON ?? join(root, '.venv/bin/python')
const port = process.env.E2E_PORT ?? '8791'

export default defineConfig({
  testDir: 'e2e',
  testMatch: /diagnosis\.spec\.ts/,
  workers: 1,
  timeout: 180_000,
  use: { baseURL: `http://127.0.0.1:${port}`, viewport: { width: 1500, height: 1000 }, headless: true },
  webServer: {
    command: `${python} web/e2e/seed_diag.py ${data} && cd server && ${python} -m app`,
    cwd: root,
    url: `http://127.0.0.1:${port}/api/datasets`,
    env: { PORT: port, DATA_DIR: data, STRATEGIES_DIR: join(root, 'web/e2e/strategies'), PYTHONPATH: join(root, 'server') },
    reuseExistingServer: false,
    timeout: 120_000,
  },
})
