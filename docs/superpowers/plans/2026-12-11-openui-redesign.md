# OpenUI Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace every non-chart control and surface in `web/` with `@openuidev/react-ui` components under one dark OpenUI theme, without changing behavior.

**Architecture:** Install OpenUI, wrap the app in `ThemeProvider`, and expose the components the app uses through one barrel file `web/src/ui.ts` so every screen imports from a single place. Then migrate screen by screen (topbar, import dialog, backtest panel, drawing tools), updating e2e selectors where Radix widgets differ from native ones, and finally delete the dead CSS.

**Tech Stack:** React 19, Vite 8, TypeScript 7, `@openuidev/react-ui` 0.20.x (Radix based), Playwright, Vitest. Chart stays klinecharts.

**Spec:** `docs/superpowers/specs/2026-12-11-openui-redesign-design.md`

## Global Constraints

- Do not touch `web/src/chart.ts`, `overlays.ts`, `drawings.ts`, `measure.ts`, `replay.ts`, `simulation.ts`, `format.ts`, `api.ts`, or anything under `server/`. No behavior or API change.
- OpenUI chart components are not used. Equity/Drawdown `Curve` SVG in `BacktestPanel.tsx` stays; only its colors come from theme tokens.
- Dark mode only. User-facing text (Indonesian/English mix) stays exactly as is.
- Peers to install in `web/`: `@openuidev/react-ui`, `@openuidev/react-lang`, `@openuidev/react-headless`, `zod`, `zustand@^4.5.5`. Import `@openuidev/react-ui/styles/index.css` once in `main.tsx`.
- Do not guess OpenUI props. After install, read the types in `web/node_modules/@openuidev/react-ui/` and the README before each new component is used.
- Own CSS is for layout only (flex, sizing, positioning). No own CSS for the look of controls.
- The working tree already has uncommitted owner changes in `App.tsx`, `BacktestPanel.tsx`, `style.css`, `e2e/app.spec.ts`. Do not commit or stash; the checkpoint after each task is `git diff --stat` plus green checks. Commit only if the owner asks.
- Checks that must be green at the end of every task: `npm run typecheck`, `npm test`, `npm run build`, and `npm run e2e` (all from `web/`).

## Review Focus

- Keyboard shortcuts in `App.tsx` (Delete/Backspace deletes the drawing, Ctrl+Z, Escape) must not fire while typing in an OpenUI `Input` or while a Radix Select/Dialog (rendered in a portal) has focus. Pin with an e2e test that types in the text-note input and in the Import dialog and presses Backspace/Escape.
- Escape inside the Import dialog or an open Select must close only that widget, not also reset the drawing tool.
- Radix `Select` is not a native `<select>`: `selectOption`, `inputValue()` and `toHaveValue` on selects in `web/e2e/app.spec.ts` stop working. Every such line gets a helper-based replacement with the same assertion strength.
- Backtest trade log with 500 rows (`MAX_ROWS`) must still render and row click must still jump to the chart; pin with the existing e2e plus a row-count check.
- Chart must still fill `main` and resize when the backtest panel opens/closes (the `ResizeObserver` depends on the container having real size). Pin by asserting the chart canvas height changes after toggling Backtest.
- File and `datetime-local` inputs: if OpenUI `Input` does not support `type="file"` / `type="datetime-local"`, keep native inputs for those two and say so in the task notes.

---

### Task 1: Install OpenUI, theme, barrel, and Vite spike

**Files:**
- Modify: `web/package.json`, `web/package-lock.json`, `web/src/main.tsx`
- Create: `web/src/ui.ts`
- Create: `docs/superpowers/notes/openui-api.md` (what you found, see step 4)

**Interfaces:**
- Produces: `web/src/ui.ts` re-exporting, by the exact OpenUI names, the components later tasks use: `Button`, `IconButton`, `Select`, `Input`, `CheckBoxGroup` or its single-checkbox equivalent, `Switch`, `Table` (or none, see Task 4), `Tabs`, `Callout`, `Tooltip`, `Dialog` (or its equivalent), `Card`, `ThemeProvider`, `createTheme`, `defaultDarkTheme`. If a name does not exist in the installed version, omit it and record the replacement in the notes file.

- [ ] **Step 1: Install the five packages in `web/`** with `npm install @openuidev/react-ui @openuidev/react-lang @openuidev/react-headless zod zustand@^4.5.5`.
- [ ] **Step 2: Spike.** In `main.tsx`, import `@openuidev/react-ui/styles/index.css`, wrap `<App />` in `ThemeProvider` with the dark theme, and temporarily render one OpenUI `Button` above the app. Run `npm run dev` and `npm run build`. Expected: both succeed and the button renders in dark theme. If either fails, stop and report the error to the owner; do not work around it.
- [ ] **Step 3: Remove the spike button.** Keep the `ThemeProvider` and CSS import. Note: `style.css` `:root` colors and OpenUI theme will both apply during migration; that is expected until Task 6.
- [ ] **Step 4: Write `docs/superpowers/notes/openui-api.md`.** For each component we need (Select, Input, Dialog, Table, Tabs, Tooltip, IconButton, Switch/Checkbox, Callout), record in one or two lines: exact export name and import path, how to give it an `aria-label`, whether Select renders a native element, whether Input accepts `type`. Later tasks follow this file.
- [ ] **Step 5: Create `web/src/ui.ts`** as the barrel described in Interfaces.
- [ ] **Step 6: Run the checks** (`typecheck`, `test`, `build`, `e2e`). Expected: all PASS, app looks unchanged apart from base font/background from the theme.

### Task 2: Shell, topbar, banner, and e2e select helper

**Files:**
- Modify: `web/src/App.tsx` (the `<nav className="topbar">` block, the error banner, and the `onKey` guard), `web/src/ParamsForm.tsx`
- Modify: `web/e2e/app.spec.ts`
- Create: `web/e2e/openui.ts`

**Interfaces:**
- Consumes: `web/src/ui.ts` from Task 1.
- Produces: `chooseOption(page: Page, label: string, option: string): Promise<void>` in `web/e2e/openui.ts` — opens the OpenUI Select identified by accessible name `label` and clicks the option whose text is `option`. Also `selectedOption(page: Page, label: string): Promise<string>` returning the visible value. Tasks 3–5 reuse both.

- [ ] **Step 1: Write the e2e helpers** in `web/e2e/openui.ts` using the findings in `openui-api.md`.
- [ ] **Step 2: Migrate the topbar** in `App.tsx`: Dataset, "Hari mulai" hour/zone, Kecepatan and Langkah selects become OpenUI `Select` with the same accessible names (`Dataset`, `Jam batas hari`, `Zona batas hari`, `Kecepatan`, `Langkah`); timeframe buttons, Data, Replay, Play/Pause, Step, Trade berikutnya, Keluar replay, Backtest become OpenUI `Button` with the same visible text (the active state uses the variant/prop OpenUI documents for selected buttons). "Indikator" `<details>` menu becomes an OpenUI popover/dropdown equivalent if one exists, otherwise keep `<details>` with a themed card; checkboxes use OpenUI's checkbox. Keep `data-testid="cursor"`. Keep the "Ke tanggal" `datetime-local` per Review Focus.
- [ ] **Step 3: Migrate the error banner** to OpenUI `Callout` keeping `role="alert"` and the dismiss button.
- [ ] **Step 4: Migrate `ParamsForm.tsx`** to OpenUI `Input`/checkbox, same `onChange` behavior (number inputs only emit when non-empty).
- [ ] **Step 5: Extend the `onKey` guard** in `App.tsx` so it also returns when the event target is inside `[role="listbox"], [role="dialog"], [role="menu"]`, and add e2e test `shortcuts ignore typing and open widgets`: type "x" + Backspace in the text-note input and assert the drawing still exists; open the Dataset select, press Escape, assert the active drawing tool is unchanged.
- [ ] **Step 6: Update `app.spec.ts`** lines using `selectOption`, `inputValue`, `toHaveValue` on topbar selects (Kecepatan, `getByLabel('Dataset')` on line ~275, "Jam/Zona batas hari") to use `chooseOption`/`selectedOption`. For line ~275 read the dataset id from `localStorage.getItem('dataset')` via `page.evaluate`.
- [ ] **Step 7: Run the checks.** Expected: all PASS including the new test.

### Task 3: Import dialog

**Files:**
- Modify: `web/src/ImportDialog.tsx`, `web/e2e/app.spec.ts` (import test, lines ~45–52)

**Interfaces:**
- Consumes: `Dialog`/equivalent, `Select`, `Input`, `Button`, `Table` or plain table from `ui.ts`; `chooseOption` from Task 2.
- Produces: the dialog keeps `role="dialog"` with accessible name `Data`, a `Tutup` button, `File CSV` and `Simbol` labelled inputs, and an `Impor` button (the e2e relies on these).

- [ ] **Step 1: Migrate** the modal wrapper to OpenUI's dialog (controlled by the existing `onClose`), the fields to OpenUI `Input`/`Select`/checkbox, the preview and saved-datasets lists to OpenUI table/list styling, buttons to `Button` (`Impor` primary). Keep `window.confirm` for delete (behavior unchanged). File input stays native, labelled `File CSV`.
- [ ] **Step 2: Update the import e2e** to any changed selectors only; assertions stay (`Simbol` value `TEST`, text `600 bar TEST`).
- [ ] **Step 3: Add e2e test `import dialog closes on Escape without resetting tool`**: select Trend line tool, open Data, press Escape, assert dialog gone and Trend line tool still active.
- [ ] **Step 4: Run the checks.** Expected: all PASS.

### Task 4: Backtest panel and simulation bar

**Files:**
- Modify: `web/src/BacktestPanel.tsx`, `web/src/SimulationBar.tsx`, `web/e2e/app.spec.ts` (backtest tests, lines ~150–225)

**Interfaces:**
- Consumes: `ui.ts` components; `chooseOption` / `selectedOption`.
- Produces: unchanged accessible contract the e2e depends on: section `aria-label="Backtest"`; buttons `Jalankan backtest`, `Semua data`, `Putar simulasi`, `Uji`; select labelled `Strategi`; checkbox labelled `Latih/uji 70/30`; tables with accessible names `Latih vs uji`, `Log trade pertama`, `Return per tahun`; svg `role="img"` named `Equity` and `Drawdown`; test ids `Trade`, `train-Trade`, `sim-*`, `sim-position`.

- [ ] **Step 1: Migrate the form column**: selects, number/datetime inputs (datetime stays native per Review Focus if unsupported), buttons, split checkbox.
- [ ] **Step 2: Migrate stats and tables.** Use OpenUI `Table` if it supports an accessible name, row `onClick`, and `title`; check by rendering 500 rows (`MAX_ROWS`) in dev. If not, keep `<table>` and style it with OpenUI theme CSS variables, and write that decision in `openui-api.md`. Win/loss colors come from theme tokens (positive/negative) instead of `.win`/`.loss` hard-coded hex.
- [ ] **Step 3: Migrate `SimulationBar.tsx`** to an OpenUI card/tag row; keep the `aria-label="Simulasi"` and test ids.
- [ ] **Step 4: Update `app.spec.ts`** backtest tests for `selectOption('donchian')` → `chooseOption(page, 'Strategi', 'donchian')`, `Kecepatan` → `chooseOption`, and `.check()` on checkboxes if the OpenUI checkbox needs `.click()`.
- [ ] **Step 5: Add e2e test `chart resizes when backtest panel toggles`**: record the chart box height, click `Backtest`, assert it shrank, click again, assert it is back within 2px.
- [ ] **Step 6: Run the checks.** Expected: all PASS.

### Task 5: Drawing tool column and selection bar

**Files:**
- Modify: `web/src/App.tsx` (the `<aside className="tools">` and `.selection` blocks), `web/e2e/app.spec.ts` (drawing tests, lines ~93–145 and ~225–275)

**Interfaces:**
- Consumes: `IconButton`, `Tooltip`, `Select`, `Button`, `Input` from `ui.ts`.
- Produces: unchanged names the e2e depends on: aside `aria-label="Alat gambar"`; tool buttons named by `TOOLS[].label`; `Magnet`, `Undo`, `Redo` buttons; `title="Daftar gambar"` trigger and `data-testid="drawing-list"`; `title="Ketebalan"` width control; `aria-label="Isi teks"` input; `Kunci`/`Buka kunci`/`Hapus`/`Sembunyikan` buttons.

- [ ] **Step 1: Migrate the 48px tool column** to `IconButton` with tooltips (keep `aria-label` and `title` strings), keep emoji/glyph icons from `overlays.ts` `TOOLS[].icon` unless `lucide-react` has an obvious equivalent for all of them; do not mix. The color picker stays a native `type=color` input wrapped for layout. Width select becomes `Select` with accessible name `Ketebalan`.
- [ ] **Step 2: Migrate the drawing list** (`details.menu.side`) to an OpenUI popover or dialog-like panel containing `Button` rows; keep `data-testid="drawing-list"`.
- [ ] **Step 3: Migrate the selection bar** (`.selection`) to an OpenUI card with `Button`s and `Input`.
- [ ] **Step 4: Update `app.spec.ts`**: `getByTitle('Ketebalan').selectOption('3')` → `chooseOption`; `getByTitle('Daftar gambar')` clicks as needed by the new trigger.
- [ ] **Step 5: Run the checks.** Expected: all PASS.

### Task 6: Remove dead CSS and final verification

**Files:**
- Modify: `web/src/style.css`

- [ ] **Step 1: Delete every rule in `style.css` that styles a control's look** (button, input, select, table, `.menu`, `.dialog`, `.modal`, `.banner`, `.win/.loss`, `.panel` colors). Keep only layout rules (`.app`, `.workspace`, `.tools` sizing, `main`, `.chart`, `.chart.picking`, `.selection` position, `.panel` sizing, `.column`). Remove the `:root` color variables unless layout rules still read them.
- [ ] **Step 2: Grep for orphans**: every `className` used in `web/src` has a rule or is an OpenUI prop; every rule in `style.css` is used. Remove the unused ones.
- [ ] **Step 3: Run the checks** (`typecheck`, `test`, `build`, `e2e`). Expected: all PASS.
- [ ] **Step 4: Visual check** with `npm run dev` and the Orca browser or Playwright screenshots: topbar, replay running, backtest open with a run, Import dialog, drawing list open. Report any layout that looks cramped and how it was handled.
