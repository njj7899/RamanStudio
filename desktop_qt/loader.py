"""Read in a worker. No workspace discovery, migrations or persistent writes."""
from __future__ import annotations

import os
import time
from pathlib import Path
from queue import Queue, Full

from PySide6.QtCore import QThread

from core.raman_config import ReaderConfig
from core.readers import load_spectrum


class ImportJob(QThread):
    def __init__(self, paths, known, parent=None):
        super().__init__(parent)
        self.options = dict(getattr(parent,"preferences",{}))
        self.paths = list(map(Path, paths))
        self.seen = set(known)
        self.items = Queue(maxsize=24)
        self.read_seconds = 0.0
        self.extensions = ReaderConfig().allowed_extensions

    def send(self, path, data=None, issue=""):
        while not self.isInterruptionRequested():
            try:
                self.items.put((path, data, issue), timeout=0.05)
                return
            except Full:
                continue

    def candidates(self):
        for path in self.paths:
            if self.isInterruptionRequested():
                return
            if not path.is_dir():
                yield path
                continue
            found = False
            def error(exc):
                self.send(Path(exc.filename or path), issue=str(exc))

            for folder, dirs, files in os.walk(path, onerror=error):
                if self.isInterruptionRequested():
                    return
                dirs.sort(key=str.casefold)
                for name in sorted(files, key=str.casefold):
                    if self.isInterruptionRequested():
                        return
                    if Path(name).suffix.lower() in self.extensions:
                        found = True
                        yield Path(folder) / name
            if not found:
                self.send(path, issue="找不到支援的光譜檔案")

    def run(self):
        try:
            for path in self.candidates():
                if self.isInterruptionRequested():
                    return
                try:
                    path = path.resolve()
                    if path in self.seen:
                        self.send(path, issue="重複路徑，已略過")
                        continue
                    start = time.perf_counter()
                    if self.options:
                        original=path.read_bytes()
                        cfg=ReaderConfig(default_exposure_s=self.options["exposure"],default_accumulations=self.options["acc"])
                        data=load_spectrum(path,cfg,options=self.options)
                        if path.read_bytes()!=original:
                            raise ValueError("讀取途中檔案有變更，請重新匯入")
                        data.source_bytes=original
                        data.import_options={k:self.options[k] for k in ("negative","intensity","zero","finite","duplicates","exposure","acc")}
                    else:
                        data = load_spectrum(path)
                    self.read_seconds += time.perf_counter() - start
                    data.x_raw.setflags(write=False)
                    data.y_raw.setflags(write=False)
                    self.seen.add(path)
                    self.send(path, data)
                except Exception as exc:
                    self.send(path, issue=str(exc))
        except Exception as exc:
            self.send(Path("批次讀取"), issue=str(exc))
