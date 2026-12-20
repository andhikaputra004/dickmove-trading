import { defineConfig } from 'vitest/config'

// OpenUI ships extension-less ESM and CSS imports: bundle it through vite so components can render in node.
export default defineConfig({ test: { include: ['tests/**/*.test.{ts,tsx}'], server: { deps: { inline: [/@openuidev/] } } } })
