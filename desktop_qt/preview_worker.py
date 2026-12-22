"""One worker per accepted request. A cancelled generation cannot publish."""
import threading
import time
import warnings

from PySide6.QtCore import QThread, Signal
from application.preview import evaluate


class PreviewJob(QThread):
    progress = Signal(int, int, int)

    def __init__(self, generation, state, tasks, parent):
        super().__init__(parent)
        self.generation = generation
        self.state = state
        self.tasks = tasks
        self.changes = {}
        self.errors = []
        self.warnings = []
        self.stop = threading.Event()

    def run(self):
        last = 0
        for step, (i, source, old) in enumerate(self.tasks, 1):
            if self.stop.is_set():
                return
            try:
                with warnings.catch_warnings(record=True) as caught:
                    result = evaluate(source, self.state.recipes[i], self.state.normalized, old)
                self.changes[i] = result
                self.warnings.extend(f"{source.metadata.display_name}：{w.message}" for w in caught)
            except Exception as exc:
                self.errors.append(f"{source.metadata.display_name}：{exc}")
            now = time.monotonic()
            if now - last > .12:
                self.progress.emit(self.generation, step, len(self.tasks))
                last = now
