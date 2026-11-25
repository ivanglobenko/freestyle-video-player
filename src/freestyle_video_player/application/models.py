"""Background model downloads with polled progress events for the UI thread."""

from collections import deque
import threading

from freestyle_video_player.adapters import model_store
from freestyle_video_player.application.i18n import tr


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
