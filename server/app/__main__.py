"""Run the app: python -m app (from the server folder). Listens on this computer only."""
import os
from pathlib import Path

import uvicorn

from .main import create_app

ROOT = Path(__file__).resolve().parents[2]

app = create_app(
    os.environ.get("DATA_DIR", ROOT / "data"),
    os.environ.get("STRATEGIES_DIR", ROOT / "strategies"),
    os.environ.get("INDICATORS_DIR", ROOT / "indicators"),
    script_timeout=float(os.environ.get("SCRIPT_TIMEOUT", "300")),
    web_dir=ROOT / "web" / "dist",
)

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", "8000")))
