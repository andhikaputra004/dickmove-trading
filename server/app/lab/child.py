"""Run a lab computation in its own process: `python -m <module> job.json out.json`.

The job is the only thing the child is told, so it can only open the partition files named in it. Progress arrives as
`PROGRESS done total` lines; cancelling or running out of time kills the process."""
import json
import queue
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from ..aggregate import BadRequest
from ..control import Cancelled

SERVER_DIR = Path(__file__).resolve().parents[2]
TIMEOUT_SECONDS = 3600


def spawn(module: str, job: dict, ctl, message: str, timeout: float = TIMEOUT_SECONDS) -> dict:
    with tempfile.TemporaryDirectory() as folder:
        job_file, out_file = Path(folder, "job.json"), Path(folder, "out.json")
        job_file.write_text(json.dumps(job))
        with open(Path(folder, "err.txt"), "w+b") as errors:
            child = subprocess.Popen([sys.executable, "-m", module, str(job_file), str(out_file)],
                                     cwd=str(SERVER_DIR), stdout=subprocess.PIPE, stderr=errors)
            deadline, lines = time.monotonic() + timeout, queue.Queue()

            def read():
                for line in child.stdout:
                    lines.put(line)
                lines.put(None)

            reader = threading.Thread(target=read, daemon=True)
            reader.start()
            try:
                while True:
                    if ctl.event.is_set():
                        raise Cancelled()
                    if time.monotonic() > deadline:
                        raise BadRequest("Percobaan melebihi batas waktu.")
                    try:
                        line = lines.get(timeout=0.1)
                    except queue.Empty:
                        continue
                    if line is None:
                        break
                    word = line.split()
                    if len(word) == 3 and word[0] == b"PROGRESS":
                        ctl.progress(int(word[1]), int(word[2]), message)
                child.wait(timeout=30)
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()
                reader.join(timeout=5)
                child.stdout.close()
            errors.seek(0)
            tail = errors.read().decode(errors="replace")[-1000:]
        if child.returncode != 0 or not out_file.exists():
            raise BadRequest("Proses percobaan berhenti (kode %s). %s" % (child.returncode, tail))
        output = json.loads(out_file.read_text())
    if "error" in output:
        raise BadRequest("Percobaan gagal: %s" % output["error"].strip().splitlines()[-1])
    return output["result"]
