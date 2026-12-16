"""Load saved cut thumbnails, preparing missing images one at a time."""

from collections import deque

from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QIcon, QPixmap

from freestyle_video_player.application.i18n import tr
from freestyle_video_player.application.worker_service import WorkerService
from freestyle_video_player.domain.clips import rational
from freestyle_video_player.domain.multicam import anchor_span, seconds
from freestyle_video_player.workers.multicam import multicam_probe_main


class ReviewThumbnails(QObject):
    def __init__(self, review):
        super().__init__(review)
        self.library = review.owner.clip_feature
        self.loader = review.owner.image_loader
        self.loader.loaded.connect(self.image_loaded)
        self.worker = self.active = self.saving = None
        self.rows, self.icons, self.errors = {}, {}, {}
        self.queue = deque()

    def update_rows(self, rows):
        self.rows = rows
        self.queue.clear()
        self.icons = {key: icon for key, icon in self.icons.items() if key in rows}
        self.errors = {key: error for key, error in self.errors.items() if key in rows}
        for key, (cut, item) in rows.items():
            if key in self.icons:
                item.setIcon(self.icons[key])
            elif key in self.errors:
                item.setToolTip(self.errors[key])
            elif key != self.active:
                self.queue.append(key)

    def poll(self, paused):
        if self.worker:
            for event in self.worker.poll():
                if self.active is None or self.saving:
                    continue
                if event["kind"] == "thumbnail":
                    try:
                        self.saving = self.library.external("store_thumbnail", *self.active, event["path"])
                    except RuntimeError as error:
                        self.failed(str(error))
                elif event["kind"] in ("worker_error", "camera_error"):
                    self.failed(event["message"])
        if paused or self.active or not self.queue:
            return
        self.active = self.queue.popleft()
        cut, _ = self.rows[self.active]
        path = cut["clip"]["thumbnail_path"]
        if path:
            self.load_image(path)
            return
        span = anchor_span(cut["spans"])
        try:
            if not self.worker or self.worker.reported_dead:
                if self.worker:
                    self.worker.close()
                self.worker = WorkerService(multicam_probe_main, {"cache": str(self.library.root / "cache")})
            at = seconds(span["part"]["origin"]) + seconds(span["begin"])
            self.worker.request({"op": "thumbnail", "token": cut["id"], "source": span["source"], "at": rational(at)})
        except (OSError, RuntimeError, ValueError) as error:
            self.failed(str(error))

    def consume(self, event):
        if event.get("kind") != "repository" or not self.saving or event["id"] != self.saving:
            return False
        self.saving = None
        if "error" in event:
            self.failed(event["error"])
        elif self.active in self.rows and event["result"]:
            cut, _ = self.rows[self.active]
            cut["clip"]["thumbnail_path"] = event["result"]
            self.load_image(event["result"])
        else:
            self.active = None
        return True

    def load_image(self, path):
        self.loader.load([path], ("review_thumbnail", self.active))

    def image_loaded(self, tag, images, error):
        if tag != ("review_thumbnail", self.active):
            return
        if error:
            self.failed(error)
            return
        if self.active in self.rows:
            item = self.rows[self.active][1]
            preview = images[0].scaled(item.listWidget().iconSize(), Qt.AspectRatioMode.KeepAspectRatio,
                                       Qt.TransformationMode.SmoothTransformation)
            icon = QIcon(QPixmap.fromImage(preview))
            self.icons[self.active] = icon
            item.setIcon(icon)
        self.active = None

    def failed(self, error):
        if self.active in self.rows:
            message = f'{tr("Миниатюра недоступна")} · {error}'
            self.errors[self.active] = message
            self.rows[self.active][1].setToolTip(message)
        self.active = None

    def close(self):
        self.loader.loaded.disconnect(self.image_loaded)
        if self.worker:
            self.worker.close()
