"""Background model downloads with polled progress events for the UI thread."""

from collections import deque
from pathlib import Path
import sys
import threading

from freestyle_video_player.adapters import model_store
from freestyle_video_player.application.i18n import tr


def usable_model(path):
    return bool(path) and (Path(path) / "manifest.json").is_file()


def model_path(current, name, data_root):
    """The chosen model folder if it still exists, else a downloaded or bundled one.

    A saved path can point into an older installation (it was stored with other settings),
    so it is checked on every start instead of being trusted.
    """
    if usable_model(current):
        return current
    bases = [Path(data_root)]
    if getattr(sys, "_MEIPASS", None):
        bases.append(Path(sys._MEIPASS))
    if getattr(sys, "frozen", False):
        bases.append(Path(sys.executable).parent)
    return next((str(base / "models" / name) for base in bases if usable_model(base / "models" / name)), current or "")


class ModelDownloads:
    def __init__(self, root, install=model_store.install):
        self.root = root
        self._install = install
        self._events = deque()
        self._cancel = threading.Event()
        self._thread = None
        self.active = None
        self.progress = (0, 0)

    def installed(self, name):
        return model_store.installed(name, self.root)

    def missing(self):
        return [name for name in model_store.catalog() if not self.installed(name)]

    def start(self, names):
        if self.active:
            raise ValueError(tr("Загрузка моделей уже идёт"))
        names = [name for name in names if not self.installed(name)]
        if not names:
            return
        self._cancel.clear()
        self.active = names[0]
        self._thread = threading.Thread(target=self._run, args=(names,), daemon=True, name="fvp-model-download")
        self._thread.start()

    def cancel(self):
        self._cancel.set()

    def _run(self, names):
        for name in names:
            self.active = name
            try:
                path = self._install(name, self.root, progress=lambda done, total, name=name: self._progress(name, done, total),
                                     cancelled=self._cancel.is_set)
            except model_store.DownloadCancelled:
                self._events.append({"kind": "model_cancelled", "name": name})
                break
            except Exception as error:  # Reported to the user; the partial file is kept for resume.
                self._events.append({"kind": "model_error", "name": name, "message": str(error)})
                break
            self._events.append({"kind": "model_installed", "name": name, "path": str(path)})
        self.active = None
        self._events.append({"kind": "models_idle"})

    def _progress(self, name, done, total):
        self.progress = (done, total)
        self._events.append({"kind": "model_progress", "name": name, "done": done, "total": total})

    def poll(self):
        events = []
        while self._events:
            events.append(self._events.popleft())
        # Coalesce progress: the UI needs only the latest value per model.
        latest = {}
        for event in events:
            if event["kind"] == "model_progress":
                latest[event["name"]] = event
        return [event for event in events if event["kind"] != "model_progress" or latest[event["name"]] is event]

    def close(self):
        self._cancel.set()
        if self._thread:
            self._thread.join(timeout=2)
