"""Window integration for M2; persistence and decoding stay behind async services."""

from fractions import Fraction
import math
from pathlib import Path
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDockWidget, QDoubleSpinBox, QFileDialog, QHBoxLayout, QLabel, QPushButton, QWidget

from freestyle_video_player.application.clips import ClipCoordinator
from freestyle_video_player.domain.clips import rational
from freestyle_video_player.ui.clip_panel import ClipPanel, ImageLoader, timestamp


CLIP_ACTION_NAMES = {
    "mark_toggle": "Начало / конец фрагмента", "mark_in": "Начало фрагмента",
    "mark_out": "Конец фрагмента", "retro": "Сохранить последние N секунд",
    "undo": "Отменить последнее действие", "retro_10": "Выбрать длительность: 10 секунд",
    "retro_20": "Выбрать длительность: 20 секунд", "retro_30": "Выбрать длительность: 30 секунд",
    "cancel_mark": "Сбросить начало фрагмента",
}


class ClipWindowMixin:
    def setup_clips(self, data_dir, enabled, restore_session):
        self.clip_feature = None
        self._clip_restore = restore_session
        self._clip_resume = None
        self._clip_reopen = None
        self._clip_closing = False
        self._clip_close_ready = False
        self._clip_interacted = False
        self._last_checkpoint = time.monotonic()
        if not enabled:
            return
        self.clip_feature = ClipCoordinator(Path(data_dir) / "Library")
        self.image_loader = ImageLoader(self)
        self.clip_panel = ClipPanel(self.image_loader)
        self.clip_dock = QDockWidget("Фрагменты", self)
        self.clip_dock.setObjectName("clipDock")
        self.clip_dock.setWidget(self.clip_panel)
        self.clip_dock.setMinimumWidth(310)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.clip_dock)
        self.clip_panel.note_requested.connect(self.open_note)
        self.clip_panel.undo_requested.connect(lambda: self.clip_action("undo"))
        self.clip_panel.page_requested.connect(lambda delta: self.clip_feature.page(delta))
        self.clip_panel.relink_requested.connect(self.relink_source)
        self.clip_panel.backup_requested.connect(self.backup_library)
        toolbar = QWidget()
        row = QHBoxLayout(toolbar)
        row.setContentsMargins(0, 0, 0, 0)
        self.mark_in_button = QPushButton("Начало")
        self.mark_out_button = QPushButton("Конец")
        self.mark_in_button.clicked.connect(lambda: self.clip_action("mark_in"))
        self.mark_out_button.clicked.connect(lambda: self.clip_action("mark_out"))
        self.mark_in_label = QLabel("IN не задан")
        self.mark_in_label.setObjectName("muted")
        self.mark_in_button.setEnabled(False)
        self.mark_out_button.setEnabled(False)
        row.addWidget(self.mark_in_button)
        row.addWidget(self.mark_out_button)
        row.addWidget(self.mark_in_label, 1)
        self.retro_seconds = QDoubleSpinBox()
        self.retro_seconds.setRange(0.1, 86400)
        self.retro_seconds.setDecimals(1)
        self.retro_seconds.setValue(20)
        self.retro_seconds.setSuffix(" с")
        self.retro_seconds.setMaximumWidth(110)
        self.retro_button = QPushButton("Сохранить последние")
        self.retro_button.setEnabled(False)
        self.retro_button.clicked.connect(lambda: self.clip_action("retro"))
        row.addWidget(self.retro_button)
        row.addWidget(self.retro_seconds)
        layout = self.centralWidget().layout()
        layout.insertWidget(layout.count() - 1, toolbar)

    def clip_open(self, path):
        if not self.clip_feature:
            return
        self._clip_interacted = False
        self._clip_resume = None
        self.clip_panel.set_media_status("Открываем запись… Клипы можно сохранять сразу.", working=True)
        self.clip_feature.open(path)

    def current_point(self):
        state = self.controller.state
        origin = state.properties.get("demuxer-start-time")
        return {"at": rational(Fraction(str(state.position))),
                "origin": rational(Fraction(str(origin))) if isinstance(origin, (int, float)) and math.isfinite(origin) else None}

    def clip_action(self, action):
        feature = self.clip_feature
        if feature is None or self._clip_closing:
            return
        try:
            if action.startswith("retro_"):
                self.retro_seconds.setValue(int(action.rsplit("_", 1)[1]))
                return
            if not feature.ready or not feature.token:
                self.statusBar().showMessage("Дождитесь открытия библиотеки")
                return
            self._clip_interacted = True
            if self.voice and (self.voice.busy or self._voice_pending) and action not in ("undo", "cancel_mark"):
                raise ValueError("Завершите голосовую заметку перед следующим клипом")
            self.user_transport_changed()
            if action == "undo":
                if self.voice and self.voice.busy:
                    self.voice.stop("cancel")
                feature.undo()
            elif action == "cancel_mark":
                feature.cancel_draft()
            else:
                if not self.controller or not self.controller.can_control or not feature.source_valid:
                    self.statusBar().showMessage("Откройте доступный исходник для разметки")
                    return
                point = self.current_point()
                if action == "mark_in" or (action == "mark_toggle" and feature.draft_intent is None):
                    feature.mark_in(point)
                elif action in ("mark_out", "mark_toggle"):
                    if feature.draft_intent is None:
                        self.statusBar().showMessage("Сначала задайте начало фрагмента")
                        return
                    lease = self.voice_lease()
                    self.controller.pause()
                    self.remember_voice(feature.finish(point), lease)
                elif action == "retro":
                    lease = self.voice_lease()
                    self.controller.pause()
                    self.remember_voice(feature.retro(point, rational(Fraction(str(self.retro_seconds.value())))), lease)
            self.statusBar().showMessage("Сохраняем…")
        except (RuntimeError, ValueError, OSError) as error:
            self.statusBar().showMessage(f"Не сохранено: {error}")
        self.refresh_clip_controls()

    def refresh_clip_controls(self):
        feature = self.clip_feature
        if feature is None:
            return
        can_mark = bool(feature.ready and feature.token and feature.source_valid and self.controller
                        and self.controller.can_control and not self._clip_closing and not (self.voice and (self.voice.busy or self._voice_pending)))
        self.mark_in_button.setEnabled(can_mark)
        self.mark_out_button.setEnabled(can_mark and feature.draft_intent is not None)
        self.retro_button.setEnabled(can_mark)
        draft = feature.draft_intent
        self.mark_in_label.setText(f"Начало: {timestamp(Fraction(*draft['at']))}" if draft else "IN не задан")
        self.clip_panel.backup_button.setEnabled(feature.ready and not self._clip_closing)
        self.clip_panel.relink_button.setEnabled(bool(feature.snapshot) and not self._clip_closing)

    def checkpoint_payload(self):
        feature = self.clip_feature
        if not feature or not feature.snapshot or feature.snapshot["session"]["open_token"] != feature.token:
            return None
        session = feature.snapshot["session"]
        if self.controller and self.controller.state.path and str(self.controller.state.path) == session["path"]:
            position = rational(Fraction(str(self.controller.state.position)))
            speed = self.controller.state.speed
        else:
            position, speed = session["position"], session["speed"]
        return {"token": feature.token, "position": position, "speed": speed,
                "retro": rational(Fraction(str(self.retro_seconds.value())))}

    def poll_clips(self):
        feature = self.clip_feature
        if feature is None:
            return
        try:
            events = feature.poll()
        except (RuntimeError, ValueError, OSError) as error:
            self.statusBar().showMessage(f"Ошибка библиотеки: {error}")
            return
        for event in events:
            kind = event["kind"]
            if self.voice and self.voice.consume(event):
                continue
            if kind == "startup":
                should_restore = self._clip_restore and not feature.token
                if self.voice:
                    self.voice.configure(event["voice_settings"])
                    self.voice.dictionary = event["dictionary"]
                    self.apply_voice_config()
                if should_restore:
                    self.restore_playlist(event.get("playlist"))
                if event["shortcuts"] is not None:
                    self.apply_clip_shortcuts(event["shortcuts"])
                else:
                    feature.save_shortcuts(self.bindings)
                snapshot = event["snapshot"]
                if should_restore and snapshot:
                    feature.token = snapshot["session"]["open_token"]
                    feature._apply(snapshot)
                    self.clip_panel.apply(snapshot)
                    if snapshot["source_exists"]:
                        self._clip_reopen = snapshot["source"]["path"]
                    else:
                        self.file_label.setText(Path(snapshot["source"]["path"]).name)
                        self.clip_panel.state.setText("Исходник недоступен. Клипы и миниатюры сохранены; укажите файл через «Найти исходник».")
                if should_restore and self.playlist_items:
                    candidate = self.playlist_items[self.playlist_index]["path"]
                    if Path(candidate).is_file():
                        self._clip_reopen = candidate
                    elif snapshot:
                        previous = snapshot["source"]["path"]
                        match = next((i for i, item in enumerate(self.playlist_items) if item["path"] == previous), None)
                        if match is not None:
                            self.playlist_index = match
                            self.refresh_playlist()
                        else:
                            self._clip_reopen = None
                self._clip_restore = False
            elif kind in ("source_bound", "relinked"):
                self.persist_playlist()
                snapshot = event["snapshot"]
                session = snapshot["session"]
                self._clip_resume = (feature.token, session["position"], session["speed"], session["retro"])
                self.retro_seconds.blockSignals(True)
                self.retro_seconds.setValue(float(Fraction(*session["retro"])))
                self.retro_seconds.blockSignals(False)
                if kind == "relinked":
                    self.open_media(snapshot["source"]["path"], clip_bound=True)
                if snapshot.get("source_changed"):
                    self.statusBar().showMessage("Файл изменился. Новая разметка хранится отдельно от предыдущей версии.")
            elif kind == "snapshot":
                self.clip_panel.apply(event["snapshot"])
            elif kind == "index_progress":
                metadata = event["metadata"]
                if event["stage"] == "ready":
                    text = "Готово · миниатюры по времени фрагментов"
                elif event["stage"] == "hash":
                    text = "Проверка файла в фоне · просмотр доступен"
                elif not metadata.get("prepare_index", True):
                    text = "Запись открыта · миниатюры по времени фрагментов"
                else:
                    text = f"Фоновая обработка · {metadata['frame_count']} кадров"
                self.clip_panel.set_media_status(text, working=event["stage"] != "ready")
            elif kind == "clip_saved":
                self.voice_clip_committed(event)
                self.statusBar().showMessage("Клип сохранён")
            elif kind == "saved":
                self.statusBar().showMessage({"mark_in": "Начало сохранено", "undo": "Действие отменено",
                                              "trim_clip": "Границы сохранены", "cancel_draft": "Начало сброшено"}[event["operation"]])
            elif kind == "shortcuts_saved":
                self.apply_clip_shortcuts(event["values"])
            elif kind == "backup_saved":
                self.clip_panel.state.setText(f"Копия библиотеки: {event['path']}\nВидеоисходники в копию не входят.")
            elif kind in ("error", "library_error"):
                self._voice_pending.pop(event.get("request_id"), None)
                self.statusBar().showMessage(f"Не сохранено: {event['message']}")
                self.clip_panel.state.setText(event["message"])
                if self._clip_closing and not feature.closing:
                    self._clip_closing = False
                    if self.voice:
                        self.voice.closing = False
                        self._voice_shutdown_started = False
                    self.centralWidget().setEnabled(True)
                    self.clip_dock.setEnabled(True)
            elif kind == "media_error":
                self.statusBar().showMessage(event["message"])
                self.clip_panel.state.setText(event["message"])
            elif kind == "status":
                self.clip_panel.state.setText(event["message"])
            elif kind == "closed":
                self._clip_close_ready = True
                self.image_loader.close()
                if self.voice:
                    self.voice.close()
                self.close_playlist()
                feature.stop_media()
                QTimer.singleShot(0, self.close)
                return
            elif kind == "repository" and "error" in event:
                self.statusBar().showMessage(f"Не сохранено: {event['error']}")
        if self._clip_reopen and self.controller and not self._clip_closing:
            path, self._clip_reopen = self._clip_reopen, None
            self.open_media(path, queued=bool(self.playlist_items and self.playlist_items[self.playlist_index]["path"] == path))
        if self._clip_resume and self.controller and self.controller.can_control:
            token, position, speed, retro = self._clip_resume
            self._clip_resume = None
            if token == feature.token and not self._clip_interacted:
                self.controller.pause()
                self.controller.set_speed(speed)
                index = self.speed.findData(speed)
                if index >= 0:
                    self.speed.blockSignals(True)
                    self.speed.setCurrentIndex(index)
                    self.speed.blockSignals(False)
                if Fraction(*position) > 0:
                    self.controller.seek(float(Fraction(*position)))
                self.statusBar().showMessage("Сессия восстановлена на паузе")
        if time.monotonic() - self._last_checkpoint >= 2 and not self._clip_closing:
            self._last_checkpoint = time.monotonic()
            payload = self.checkpoint_payload()
            if payload:
                feature.checkpoint(payload["position"], payload["speed"], payload["retro"])
        self.refresh_clip_controls()

    def apply_clip_shortcuts(self, values):
        from freestyle_video_player.ui.window import normalize_shortcuts
        try:
            self.bindings = normalize_shortcuts({**self.bindings, **values})
            self._bind_shortcuts()
        except ValueError as error:
            self.statusBar().showMessage(f"Сочетания не применены: {error}")

    def relink_source(self):
        path, _ = QFileDialog.getOpenFileName(self, "Найти тот же исходник", "", "Видео (*);;Все файлы (*)")
        if path:
            try:
                self.clip_feature.relink(path)
            except (RuntimeError, ValueError) as error:
                self.statusBar().showMessage(str(error))

    def backup_library(self):
        try:
            self.clip_feature.backup()
            self.statusBar().showMessage("Создаём резервную копию библиотеки…")
        except RuntimeError as error:
            self.statusBar().showMessage(str(error))

    def close_clips(self, event):
        if self.clip_feature is None or self._clip_close_ready:
            return False
        event.ignore()
        if not self._clip_closing:
            self._clip_closing = True
            self.centralWidget().setEnabled(False)
            self.clip_dock.setEnabled(False)
            self.statusBar().showMessage("Сохраняем сессию…")
            if self.voice_before_close():
                self.clip_feature.close(self.checkpoint_payload())
        return True
