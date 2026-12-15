"""Fingerprint session sources off the UI thread and rebind verified copies."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from PySide6.QtWidgets import QFileDialog, QInputDialog

from freestyle_video_player.adapters.files import assert_identity, file_sha, identify
from freestyle_video_player.application.i18n import tr


def checked_digest(path, expected, cancel):
    def checkpoint():
        if cancel.is_set():
            raise InterruptedError()

    identity = expected or identify(path)
    assert_identity(path, identity)
    digest = file_sha(path, checkpoint)
    assert_identity(path, identity)
    return identity, digest


class ReviewSources:
    def __init__(self, review):
        self.review = review
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="fvp-source-hash")
        self.sources = []
        self.queue = deque()
        self.requests = {}
        self.future = None
        self.cancel = Event()
        self.generation = 0

    def reset(self):
        self.cancel.set()
        if self.future:
            self.future.cancel()
        self.cancel = Event()
        self.future = None
        self.generation += 1
        self.sources = []
        self.queue.clear()

    def request(self, operation, *args):
        token = self.review.owner.clip_feature.external(operation, *args)
        self.requests[token] = (operation, self.generation)

    def load(self, project_id):
        self.reset()
        self.request("review_sources", project_id)

    def consume(self, event):
        if event.get("kind") != "repository" or event.get("id") not in self.requests:
            return False
        operation, generation = self.requests.pop(event["id"])
        if generation != self.generation:
            return True
        if "error" in event:
            self.review.statusBar().showMessage(event["error"])
        elif operation == "review_sources":
            self.sources = event["result"]
            self.queue.extend((source, None, False) for source in self.sources if source["available"] and not source["sha256"])
            if any(not source["available"] for source in self.sources):
                self.review.statusBar().showMessage(tr("Исходник недоступен. Клипы и миниатюры сохранены; укажите файл через «Найти исходник»."))
        return True

    def choose(self, legacy=None):
        sources = [legacy] if legacy else self.sources
        if not sources:
            return
        missing = [source for source in sources if not source.get("available", False)]
        choices = missing or sources
        source = choices[0]
        if len(choices) > 1:
            paths = [item["path"] for item in choices]
            choice, ok = QInputDialog.getItem(self.review, tr("Найти исходник…"), tr("Записи и сессии"), paths, editable=False)
            if not ok:
                return
            source = choices[paths.index(choice)]
        path, _ = QFileDialog.getOpenFileName(self.review, tr("Найти исходник…"), source["path"])
        if path:
            self.review.pause()
            self.review.save_state()
            self.queue.appendleft((source, path, bool(legacy)))
            self.review.statusBar().showMessage(tr("Проверяем выбранный исходник…"))

    def poll(self):
        if self.future and self.future.done():
            try:
                identity, digest = self.future.result()
                source, path, legacy = self.active
                if path:
                    self.review.submit(("relocated", legacy), "relink_review_source", source["id"], identity["path"], identity, digest)
                else:
                    self.request("record_review_hash", source, digest)
            except (OSError, RuntimeError, ValueError) as error:
                self.review.statusBar().showMessage(str(error))
            self.future = None
        if not self.future and self.queue and not self.review._closing:
            self.active = self.queue.popleft()
            source, path, legacy = self.active
            self.future = self.executor.submit(checked_digest, path or source["path"],
                                               None if path else source["identity"], self.cancel)

    def close(self):
        self.reset()
        self.executor.shutdown(wait=False, cancel_futures=True)
