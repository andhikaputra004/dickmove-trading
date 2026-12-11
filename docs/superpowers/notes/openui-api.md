# OpenUI API notes (`@openuidev/react-ui` 0.20.3, checked in web/node_modules)

- Vite 8 + React 19 build and dev work. Setup: `ThemeProvider mode="dark"` + `import '@openuidev/react-ui/styles/index.css'` in `main.tsx`.
- Baseline before migration: `npm run e2e` is 9/10; "run the sample strategy and a Python indicator" already failed (0 trades, `app.spec.ts:159`) before any OpenUI change.
- e2e serves `web/dist` (server `web_dir`), so run `npm run build` before `npm run e2e`.
- `Button`: `variant` primary|secondary|tertiary, `size` extra-small|small|medium|large, `buttonType` normal|destructive, plain button props.
- `IconButton`: `icon` (ReactNode, required), `variant`, `size`, `shape`, `appearance`, plain button props (so `aria-label`, `title` work).
- `Select` is Radix compound: `Select value onValueChange` > `SelectTrigger aria-label` > `SelectValue`; `SelectContent` > `SelectItem value`. Not native: no `selectOption`. An item with empty-string value is not allowed. Wrapped as `Dropdown` (native-like API: `label`, `value`, `options`, `onChange`) in `src/ui.tsx`; e2e uses `chooseOption`/`selectedOption` from `e2e/openui.ts`.
- `Input`: plain input props (`type`, `value`, `onChange`, `aria-label`), `size` small|medium|large. `type=file`/`datetime-local`/`color` stay native where noted.
- `CheckBoxItem`: `label`, `checked`, `onChange(checked: boolean)`; renders a Radix checkbox button (role checkbox), so use `.click()`/`setChecked` in e2e.
- `Modal` is not in the main index: import from `@openuidev/react-ui/Modal`. Props `title` (becomes accessible name via aria-labelledby), `open`, `onOpenChange`, `size`. It listens to Escape on `document` itself and portals into `body`.
- `Table`, `TableHeader/Body/Row/Head/Cell`, `ScrollableTable`: thin wrappers over table elements, accept normal HTML attrs (`aria-label`, `onClick`, `title`).
- `Callout`: `variant` info|danger|warning|success|neutral, `title`, `description`, plain div attrs.
- `TooltipWrapper`: `tooltipContent`, `side`, wraps children.
