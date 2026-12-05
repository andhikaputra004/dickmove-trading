"""User strategy and indicator files. Listing only parses them; running happens in a separate process.

This is crash isolation, not a security sandbox: a script can do anything your user account can.
"""
import ast
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from .aggregate import BadRequest
from .storage import NotFound

SERVER_DIR = Path(__file__).resolve().parents[1]
NAME = re.compile(r"^[A-Za-z0-9_]+$")


def describe(path: Path) -> dict:
    info = {"name": path.stem, "params": {}, "pane": "main", "error": None}
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                if node.targets[0].id == "PARAMS":
                    info["params"] = ast.literal_eval(node.value)
                elif node.targets[0].id == "PANE":
                    info["pane"] = ast.literal_eval(node.value)
        json.dumps(info)
    except SyntaxError as error:
        info["error"] = "Baris %s: %s" % (error.lineno, error.msg)
    except (ValueError, TypeError, UnicodeDecodeError):
        info["params"] = {}
        info["error"] = "PARAMS dan PANE harus berupa nilai literal (angka, teks, dict)."
    return info


def listing(folder: Path) -> list:
    return [describe(path) for path in sorted(Path(folder).glob("*.py")) if NAME.match(path.stem)]


def find(folder: Path, name: str) -> Path:
    path = Path(folder) / ("%s.py" % name)
    if not NAME.match(name) or not path.is_file():
        raise NotFound("Script tidak ditemukan: %s" % name)
    return path


def execute(job: dict, timeout: float) -> dict:
    with tempfile.TemporaryDirectory() as folder:
        job_file, out_file = Path(folder) / "job.json", Path(folder) / "out.json"
        job_file.write_text(json.dumps(job))
        try:
            process = subprocess.run(
                [sys.executable, "-m", "app.worker", str(job_file), str(out_file)], cwd=str(SERVER_DIR),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise BadRequest("Timeout: script dihentikan setelah %g detik." % timeout)
        if not out_file.exists():
            tail = process.stderr.decode("utf-8", errors="replace")[-2000:]
            raise BadRequest("Script berhenti tanpa hasil (kode %s).\n%s" % (process.returncode, tail))
        output = json.loads(out_file.read_text())
    if "error" in output:
        raise BadRequest(output["error"])
    return output["result"]
