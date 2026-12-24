# Trading Research - Installation

Trading Research is a local, single-user app. A Python server (FastAPI) serves the API and the built web app,
which is a React + [KLineChart](https://klinecharts.com) front end. Everything runs on your computer and listens on
`127.0.0.1` only.

## Requirements

| Tool | Version | Check with |
|---|---|---|
| Python | 3.9 or newer (with `venv` and `pip`) | `python3 --version` |
| Node.js | 20.19+ or 22.12+ (includes `npm`) | `node --version` |
| Git | any recent version | `git --version` |
| Rust (`cargo`) | stable, from <https://rustup.rs> | `cargo --version` |

Rust is optional for running the app and required for `./test.sh`. Without it the server uses the pure Python engine.

Supported on macOS and Linux. On Windows, use WSL or Git Bash, because `setup.sh`, `start.sh` and `test.sh` are
shell scripts. About 500 MB of disk space is needed (Python packages, `node_modules` and the Chromium browser used by
the end-to-end tests).

## Quick install

```sh
git clone <repository-url> trading-research
cd trading-research
./setup.sh      # one time only
./start.sh      # builds the web app and starts the server
```

Then open <http://127.0.0.1:8000>.

If the scripts are not executable, run `chmod +x setup.sh start.sh test.sh` first.

## What `setup.sh` does

1. Creates a Python virtual environment in `.venv/`.
2. Installs the Python packages from `server/requirements.txt` (FastAPI, uvicorn, pandas, numpy, pyarrow, pytest, ...).
3. Runs `npm install` in `web/`.
4. Downloads Chromium for the Playwright end-to-end tests (`npx playwright install chromium`).

Between steps 2 and 3, when `cargo` is installed, it installs `maturin` and builds the Rust engine with
`maturin develop --release` (module `_dickmove_rs`). Run `./setup.sh` again after changing `rust/`.

## Manual install

Use this if you cannot run the scripts.

```sh
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r server/requirements.txt
.venv/bin/pip install "maturin>=1.7,<2.0"          # optional, needs cargo
VIRTUAL_ENV="$PWD/.venv" .venv/bin/maturin develop --release -m rust/dickmove-py/Cargo.toml

cd web
npm install
npx playwright install chromium   # only needed to run the browser tests
npx vite build                    # builds web/dist, which the server serves
cd ../server
../.venv/bin/python -m app        # http://127.0.0.1:8000
```

## Run for development

Use two terminals, so the page reloads when you change code:

```sh
# terminal 1: API server (http://127.0.0.1:8000)
cd server && ../.venv/bin/python -m app

# terminal 2: web app with hot reload (the URL is printed by Vite)
cd web && npm run dev
```

After changing web code, run `npx vite build` (or `./start.sh`) again before using port 8000 or running the
end-to-end tests, because the server serves the built files in `web/dist`.

## Configuration

Set these environment variables before starting the server:

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | `8000` | Port to listen on, for example `PORT=8001 ../.venv/bin/python -m app` |
| `DATA_DIR` | `./data` | Where imported data, drawings and results are stored (not tracked by git) |
| `STRATEGIES_DIR` | `./strategies` | Folder with your strategy scripts |
| `INDICATORS_DIR` | `./indicators` | Folder with your indicator scripts |
| `SCRIPT_TIMEOUT` | `300` | Maximum run time of a strategy or indicator script, in seconds |

## Check the installation

```sh
./test.sh
```

This runs the static invariant checks, `cargo test`, the Python API tests twice (Rust engine, then pure Python), the
TypeScript type check, the unit tests, a production build and the Playwright browser tests. It stops with an error
when `_dickmove_rs` is not built, and when a tracked file was changed by the tests. For a quicker check, run only the fast parts:

```sh
.venv/bin/pytest -q server
cd web && npm run typecheck && npm test
```

The end-to-end tests start their own server on port 8765 with a temporary data folder, so they never touch your real
data. Run the whole file together (`npx playwright test`): some tests rely on the dataset imported by an earlier test.

## First use

1. Click **Data** and import an M1 CSV file. MetaTrader exports without a header
   (`2004.06.11,05:18,O,H,L,C,volume`) and CSV files with the header `time,open,high,low,close,volume` are detected
   automatically. Choose the correct source time zone.
2. All other timeframes are built from the M1 data.
3. Usage notes for the chart, replay, drawing tools, strategies and indicators will be added later.

## Troubleshooting

- **`Address already in use`**: another program uses port 8000. Start on another port, for example
  `PORT=8001 ../.venv/bin/python -m app`.
- **`python3: command not found` or an old Python**: install Python 3.9 or newer, delete `.venv`, and run
  `./setup.sh` again.
- **`npm install` fails with an engine or version error**: update Node.js to 20.19+ or 22.12+.
- **The page is blank or shows old features**: the web app is not built or is out of date. Run `cd web && npx vite build`
  and reload.
- **`ModuleNotFoundError` when starting the server**: start it with `.venv/bin/python`, not with the system Python.
- **Playwright cannot find a browser**: run `cd web && npx playwright install chromium`.
- **Python `pyarrow` or `numpy` fails to install**: upgrade pip (`.venv/bin/pip install --upgrade pip`) and try again;
  on very new Python versions, use Python 3.11 or 3.12.

## Quant Lab

Uji berpasangan "kontrol vs BOS" dengan protokol beku, partisi data pengembangan, dan holdout tersegel:
see [docs/quant-lab/README.md](docs/quant-lab/README.md).

## Security note

Strategy and indicator scripts run on your computer with full access to it. They are not sandboxed. Read a script
before you run it if someone else wrote it.
