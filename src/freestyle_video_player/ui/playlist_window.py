"""Camera file queues; chronological probing is separate from the GUI and playback."""

from freestyle_video_player.application.i18n import tr

from pathlib import Path
from uuid import uuid4

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QPushButton, QWidget

from freestyle_video_player.application.player import Phase
from freestyle_video_player.application.worker_service import WorkerService
from freestyle_video_player.workers.playlist import playlist_main

from freestyle_video_player.ui.localized_widgets import QComboBox, QPushButton, QWidget


class PlaylistWindowMixin:
    def setup_playlist(self, enabled):
        self._playlist_enabled = enabled
        self.playlist_items = []
        self.playlist_index = 0
        self._playlist_token = None
        self._playlist_worker = None
        self._playlist_transition = None
        self._playlist_loaded = False
        self._playlist_eof_generation = None
        if not enabled:
            return
        toolbar = QWidget()
        row = QHBoxLayout(toolbar)
        row.setContentsMargins(0, 0, 0, 0)
        self.previous_file = QPushButton(tr("пред."))
        self.previous_file.setAccessibleName(tr("Предыдущее видео"))
        self.previous_file.setToolTip(tr("Предыдущее видео"))
        self.next_file = QPushButton(tr("след."))
        self.next_file.setAccessibleName(tr("Следующее видео"))
        self.next_file.setToolTip(tr("Следующее видео"))
        self.file_queue = QComboBox()
        self.file_queue.setMinimumContentsLength(18)
        self.previous_file.clicked.connect(lambda: self.advance_file(-1))
        self.next_file.clicked.connect(lambda: self.advance_file(1))
        self.file_queue.activated.connect(self.choose_queued_file)
        row.addWidget(self.previous_file)
        row.addWidget(self.file_queue, 1)
        row.addWidget(self.next_file)
        self.centralWidget().layout().insertWidget(2, toolbar)
        self.file_label.hide()  # The queue already contains the current filename.
        self.refresh_playlist()

    def open_files(self, paths):
        if not paths:
            return
        if not self._playlist_enabled:
            self.open_media(paths[0])
            return
        self._clip_restore = False
        self._playlist_token = uuid4().hex
        if self._playlist_worker:
            self._playlist_worker.close()
        try:
            self._playlist_worker = WorkerService(playlist_main)
            self._playlist_worker.request({"op": "order", "token": self._playlist_token, "paths": [str(path) for path in paths]})
        except (OSError, RuntimeError) as error:
            if self._playlist_worker:
                self._playlist_worker.close()
            self._playlist_worker = None
            self.statusBar().showMessage(str(error))
            return
        self.statusBar().showMessage(tr("Читаем даты записей и готовим очередь…"))

    def refresh_playlist(self):
        if not hasattr(self, "file_queue"):
            return
        self.file_queue.blockSignals(True)
        self.file_queue.clear()
        for index, item in enumerate(self.playlist_items):
            self.file_queue.addItem(f"{index + 1}/{len(self.playlist_items)} · {Path(item['path']).name}")
            self.file_queue.setItemData(index, item["path"], 3)  # ToolTipRole
        self.file_queue.setCurrentIndex(self.playlist_index)
        self.file_queue.blockSignals(False)
        self.previous_file.setEnabled(self.playlist_index > 0)
        self.next_file.setEnabled(self.playlist_index + 1 < len(self.playlist_items))

    def persist_playlist(self):
        if self.clip_feature and self.clip_feature.ready and not self._clip_closing:
            self.clip_feature.external("save_playlist", self.playlist_items, self.playlist_index)

    def single_file_queue(self, path):
        self._playlist_token = None
        self.playlist_items = [{"path": str(Path(path).absolute()), "order_basis": "selection"}]
        self.playlist_index = 0
        self.refresh_playlist()
        self.persist_playlist()

    def choose_queued_file(self, index, automatic=False):
        if not 0 <= index < len(self.playlist_items) or not self.controller:
            return
        if self.voice and self.voice.busy:
            if automatic:
                return
            self.voice.stop("file_changed")
        self.user_transport_changed()
        playing = automatic or self.controller.state.desired_playing
        speed = self.controller.state.speed
        self.playlist_index = index
        self._clip_reopen = None
        self.open_media(self.playlist_items[index]["path"], queued=True)
        self._clip_interacted = True
        self._playlist_transition = (self.controller.state.generation, playing, speed)
        self.refresh_playlist()
        self.persist_playlist()

    def advance_file(self, delta, automatic=False):
        self.choose_queued_file(self.playlist_index + delta, automatic)

    def restore_playlist(self, value):
        if value and value.get("items"):
            self.playlist_items = value["items"]
            self.playlist_index = min(value.get("index", 0), len(self.playlist_items) - 1)
            self.refresh_playlist()

    def poll_playlist(self):
        if self._playlist_worker:
            for event in self._playlist_worker.poll():
                if event.get("token") != self._playlist_token:
                    continue
                if event["kind"] == "playlist":
                    self.playlist_items, self.playlist_index = event["items"], 0
                    self.refresh_playlist()
                    self.persist_playlist()
                    if self.playlist_items:
                        self.choose_queued_file(0)
                    if event["errors"]:
                        self.statusBar().showMessage(tr('Недоступных файлов: {v0}; доступные добавлены в очередь').format(v0=len(event['errors'])))
                elif event["kind"] == "error":
                    self.statusBar().showMessage(event["message"])
        if not self.controller or self._clip_closing:
            return
        state = self.controller.state
        if self._playlist_transition and self.controller.can_control:
            generation, playing, speed = self._playlist_transition
            self._playlist_transition = None
            if generation == state.generation:
                self._clip_interacted = True
                self._clip_resume = None
                self.controller.set_speed(speed)
                if playing:
                    self.controller.play()
        if state.phase == Phase.ENDED and state.properties.get("_ended_playing") and self._playlist_eof_generation != state.generation:
            self._playlist_eof_generation = state.generation
            if self.playlist_index + 1 < len(self.playlist_items) and not (self.voice and self.voice.busy):
                self.advance_file(1, automatic=True)

    def close_playlist(self):
        if self._playlist_worker:
            self._playlist_worker.close()
            self._playlist_worker = None
