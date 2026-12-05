import { defineConfig } from '@playwright/test'
import { mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

// A throwaway data folder, so tests never touch real data. The server serves the built web app.
process.env.E2E_DATA_DIR ??= mkdtempSync(join(tmpdir(), 'trading-e2e-'))
const root = resolve(import.meta.dirname, '..')

export default defineConfig({
  testDir: 'e2e',
  workers: 1,
  use: { baseURL: 'http://127.0.0.1:8765', viewport: { width: 1400, height: 900 } },
  webServer: {
    command: `${join(root, '.venv/bin/python')} -m app`,
    cwd: join(root, 'server'),
    url: 'http://127.0.0.1:8765/api/datasets',
    env: { PORT: '8765', DATA_DIR: process.env.E2E_DATA_DIR },
    reuseExistingServer: false,
  },
})
