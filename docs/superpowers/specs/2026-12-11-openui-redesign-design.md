# Redesign web UI with OpenUI components (chart excluded)

Date: 2026-12-11. Status: draft, waiting for approval.

## Intent and why
The current UI (hand-written HTML elements plus a 57-line `web/src/style.css`) looks rough. The owner wants it standardized on one design system: `@openuidev/react-ui` (OpenUI, MIT). Success: every non-chart control and surface is an OpenUI component under one OpenUI theme, and the app looks consistent. Behavior does not change.

## Goals
- Replace buttons, selects, inputs, checkboxes, tables, tabs, dialogs, popover menus, and banners in `App.tsx`, `BacktestPanel.tsx`, `ImportDialog.tsx`, `ParamsForm.tsx`, `SimulationBar.tsx` with OpenUI components.
- One dark theme through OpenUI `ThemeProvider`. Win/loss colors (`.win`, `.loss`) mapped to theme tokens.
- Keep the dense trading layout (48px tool column, bottom backtest panel). A small amount of own CSS for layout is fine; own CSS for look of controls is not.

## Non-goals
- The klinecharts chart (`chart.ts`, `overlays.ts`, `drawings.ts`, canvas colors) is untouched. OpenUI chart components are not used.
- No LLM / OpenUI Lang / generative UI. Only the static components from `@openuidev/react-ui`.
- No behavior, API, or server changes.

## Anti-goals
- A result that is "OpenUI theme on plain HTML" (the option rejected below).
- Breaking replay, simulation, drawing tools, or backtest flows.

## Constraints
- React 19, Vite 8, TypeScript. OpenUI needs peers `@openuidev/react-lang`, `@openuidev/react-headless`, `zod`, `zustand` (^4.5.5), plus `import '@openuidev/react-ui/styles/index.css'`. Vite 8 compatibility is unverified (OpenUI docs do not mention Vite).
- Existing tests must keep passing: `web/tests/*.test.ts` (vitest, logic only) and `web/e2e/app.spec.ts` (Playwright). E2E selectors (roles, aria-labels like "Return per tahun", `data-testid`) must keep working, or be updated in the same change with equal coverage.
- The user-facing text stays as is (Indonesian/English mix).

## Approaches
- **A. Full replacement with OpenUI components (chosen by owner).** Most consistent, matches the ask. Risk: OpenUI components are looser than the dense trading layout, so some tuning is needed.
- B. OpenUI theme/tokens only on existing HTML. Fast, but not really using OpenUI. Rejected.
- C. Phased migration. Same work as A split into reviewable steps. Adopted as the order of work inside A.

## Decided
- Full replacement (A), executed in phases (C): 1) install + theme + verify with Vite, 2) app shell/topbar and `ImportDialog`, 3) `BacktestPanel` + `ParamsForm` + `SimulationBar`, 4) drawing tool column, 5) delete dead CSS.

## Left to the builder (my calls, owner can change)
- **First step is a spike:** install the packages and render one `Button` in Vite 8. If it fails, stop and report; don't work around it silently.
- **Equity/Drawdown curves** in `BacktestPanel` (small SVG polylines) are not the main chart; call: keep them as-is, only use theme colors.
- **Tool column icons:** use OpenUI `IconButton`/`Tooltip` and `lucide-react` (already an OpenUI dependency) where it fits; keep tool ids from `overlays.ts`.
- **Dense tables:** use OpenUI `Table` if it handles ~hundreds of rows and row click; otherwise keep a plain `<table>` styled with theme tokens, and say so.
- Dark mode only (current app is dark only).
- Not committed yet; commit only when the owner asks.
