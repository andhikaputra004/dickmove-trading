"""Progress and cooperative cancellation handed to long runs. The synchronous endpoints pass a Control nobody cancels."""
import threading


class Cancelled(Exception):
    """The user cancelled the job; raised at the next safe point (between runs, or by killing the child process)."""


class Control:
    def __init__(self, on_progress=None):
        self.event = threading.Event()
        self._on_progress = on_progress

    def check(self):
        if self.event.is_set():
            raise Cancelled()

    def progress(self, done: int, total: int, message: str = ""):
        if self._on_progress:
            self._on_progress(done, total, message)


NO_CONTROL = Control()
