import { defineConfig } from '@playwright/test'
import { mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

// A throwaway data folder, so tests never touch real data. The server serves the built web app.
process.env.E2E_DATA_DIR ??= mkdtempSync(join(tmpdir(), 'trading-e2e-'))
const root = resolve(import.meta.dirname, '..')
const port = process.env.E2E_PORT ?? '8765' // override when another server already holds 8765

export default defineConfig({
  testDir: 'e2e',
  // needs seeded data: it has its own configuration, playwright.diag.config.ts
  testIgnore: /diagnosis\.spec\.ts/,
  workers: 1,
  use: { baseURL: `http://127.0.0.1:${port}`, viewport: { width: 1400, height: 900 } },
  webServer: {
    command: `${join(root, '.venv/bin/python')} -m app`,
    cwd: join(root, 'server'),
    url: `http://127.0.0.1:${port}/api/datasets`,
    env: { PORT: port, DATA_DIR: process.env.E2E_DATA_DIR },
    reuseExistingServer: false,
  },
})
