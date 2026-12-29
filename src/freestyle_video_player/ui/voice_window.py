"""Recording controls, pause lease, note editor and speech model configuration."""

from freestyle_video_player.application.i18n import tr

import sys

from PySide6.QtCore import QCoreApplication, QMicrophonePermission, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel,
                               QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout, QWidget)

from freestyle_video_player.application.voice import VoiceCoordinator
from freestyle_video_player.ui.notes import DictionaryDialog, NoteDialog, NoteSettingsDialog

from freestyle_video_player.ui.localized_widgets import QCheckBox, QComboBox, QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QPushButton, QWidget

VOICE_ACTION_NAMES = {"voice_record": tr("Записать заметку к выбранному клипу"), "voice_stop": tr("Завершить голосовую заметку"),
                      "voice_cancel": tr("Отменить голосовую запись")}


class MicrophoneComboBox(QComboBox):
    opening = Signal()

    def showPopup(self):
        self.opening.emit()
        super().showPopup()

    def apply_devices(self, devices, selected):
        popup_open = self.view().isVisible()
        self.clear()
        self.addItem(tr("Микрофон по умолчанию"), "")
        for device in devices:
            self.addItem(device["name"], device["id"])
        if selected and self.findData(selected) < 0:
            self.addItem(tr("Выбранный микрофон недоступен"), selected)
        self.setCurrentIndex(max(0, self.findData(selected)))
        if popup_open:
            # Resize an already open popup after the asynchronous device reply;
            # calling the base method avoids requesting the list again.
            super().showPopup()


class SpeechModelHelpDialog(QDialog):
    def __init__(self, model_path, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Подготовка модели речи"))
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(650, 390)
        layout = QVBoxLayout(self)
        for text in (
            tr("Распознавание реализовано. Для него отдельно нужна локальная модель Whisper (около 500 МБ). Записанные аудиозаметки уже сохранены."),
            tr("Один раз выполните эту команду в PowerShell из папки исходников проекта. Для подготовки требуется интернет; распознавание затем работает без сети."),
        ):
            label = QLabel(text)
            label.setWordWrap(True)
            layout.addWidget(label)
        command = QPlainTextEdit(r'.\.venv\Scripts\python.exe tools\prepare_speech_model.py --output ".\data\models\whisper-small"')
        command.setReadOnly(True)
        command.setMaximumHeight(85)
        layout.addWidget(command)
        for text in (
            tr("Затем: «Заметки → Выбрать модель речи…» → папка data/models/whisper-small с manifest.json. В сохранённой заметке нажмите «Распознать снова». Перезаписывать звук не нужно."),
            tr("Для portable exe можно подготовить модель на другом компьютере и перенести всю папку. При сборке включайте её параметром --speech-model."),
            tr("Выбранная папка: ") + (model_path or tr("не указана")),
        ):
            label = QLabel(text)
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(label)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText(tr("Закрыть"))
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class VoiceWindowMixin:
    def setup_voice(self, enabled, capture_factory=None):
        self.voice = VoiceCoordinator(self.clip_feature, capture_factory) if enabled else None
        self._voice_epoch = 0
        self._voice_pending = {}
        self._note_dialog = self._dictionary_dialog = self._names_dialog = None
        self._note_open_requests = {}
        self._last_note_request = None
        self._note_settings_dialog = None
        self._voice_shutdown_started = False
        self._mic_permission_pending = False
        if not enabled:
            return
        panel = QWidget()
        rows = QHBoxLayout(panel)
        rows.setContentsMargins(0, 0, 0, 0)
        self.auto_voice = QCheckBox(tr("Голос после клипа"))
        self.auto_voice.setChecked(True)
        self.auto_voice.toggled.connect(self.save_voice_settings)
        self.voice_label = QLabel(tr("Голосовая заметка"))
        self.voice_label.setWordWrap(True)
        self.voice_level = QProgressBar()
        self.voice_level.setRange(0, 100)
        self.voice_level.setMaximumWidth(90)
        self.voice_level.setTextVisible(False)
        self.voice_stop_button = QPushButton(tr("Завершить"))
        self.voice_cancel_button = QPushButton(tr("Отменить запись"))
        self.voice_stop_button.clicked.connect(lambda: self.voice.stop())
        self.voice_cancel_button.clicked.connect(lambda: self.voice.stop("cancel"))
        rows.addWidget(self.auto_voice)
        rows.addWidget(self.voice_label, 1)
        rows.addWidget(self.voice_level)
        rows.addWidget(self.voice_stop_button)
        rows.addWidget(self.voice_cancel_button)
        self.centralWidget().layout().insertWidget(self.centralWidget().layout().count() - 1, panel)
        self.clip_panel.record_button = QPushButton(tr("Записать голосовую заметку"))
        self.clip_panel.record_button.clicked.connect(lambda: self.voice_action("voice_record"))
        self.clip_panel.layout().insertWidget(self.clip_panel.layout().count() - 3, self.clip_panel.record_button)
        menu = self.notes_menu = self.menuBar().addMenu(tr("Заметки"))
        self.note_settings_action = menu.addAction(tr("Настройки заметок…"), self.edit_note_settings)
        menu.addSeparator()
        menu.addAction(tr("Выбрать модель речи…"), self.choose_speech_model)
        menu.addAction(tr("Как подготовить модель речи…"), self.speech_model_help)
        menu.addAction(tr("Обновить список микрофонов"), self.request_microphones)
        menu.addAction(tr("Повторить сохранение аудио"), lambda: self.voice.retry_audio())
        self.device_combo = MicrophoneComboBox()
        self.device_combo.addItem(tr("Микрофон по умолчанию"), "")
        self.device_combo.setAccessibleName(tr("Выбранный микрофон"))
        self.device_combo.setMaximumWidth(250)
        self.device_combo.activated.connect(self.save_voice_settings)
        self.device_combo.opening.connect(self.request_microphones)
        # Device selection remains visible and does not open a microphone by itself.
        rows.insertWidget(1, self.device_combo)
        self.device_refresh = QPushButton("↻")
        self.device_refresh.setFixedWidth(34)
        self.device_refresh.setStyleSheet("padding: 4px;")
        self.device_refresh.setToolTip(tr("Обновить список микрофонов"))
        self.device_refresh.setAccessibleName(tr("Обновить список микрофонов"))
        self.device_refresh.clicked.connect(self.request_microphones)
        rows.insertWidget(2, self.device_refresh)
        menu.addAction(tr("Словарь трюков…"), self.edit_dictionary)
        menu.addAction(tr("Имена каякеров…"), self.edit_names)
        menu.addAction(tr("Импорт словаря…"), lambda: self.dictionary_file(False))
        menu.addAction(tr("Экспорт словаря…"), lambda: self.dictionary_file(True))
        self.refresh_voice_controls()

    def user_transport_changed(self):
        self.processing_manual_transport()
        self._voice_epoch += 1
        self._voice_pending.clear()
        if self.voice:
            self.voice.invalidate_resume()
        self._playlist_transition = None

    def voice_lease(self):
        state = self.controller.state
        return {"generation": state.generation, "epoch": self._voice_epoch, "playing": state.desired_playing}

    def remember_voice(self, request, lease):
        if self.voice and self.auto_voice.isChecked():
            self._voice_pending[request] = lease

    def voice_action(self, action):
        if not self.voice or self._clip_closing:
            return
        try:
            if action == "voice_stop":
                self.voice.stop()
            elif action == "voice_cancel":
                self.voice.stop("cancel")
            else:
                clip = self.clip_panel.selected()
                if clip is None:
                    raise ValueError(tr("Сначала выберите клип"))
                self.user_transport_changed()
                lease = self.voice_lease() if self.controller and self.controller.can_control else None
                if self.controller:
                    self.controller.pause()
                self.begin_voice(clip["id"], lease)
        except (RuntimeError, ValueError, OSError) as error:
            self.statusBar().showMessage(str(error))

    def open_note(self, clip, *, parent=None):
        if self.voice:
            parent = parent or self
            if self._note_dialog:
                dialog = self._note_dialog
                if dialog.note['clip_id'] == clip['id'] or dialog.dirty or dialog.saving:
                    if dialog.note['clip_id'] != clip['id']:
                        dialog.status.setText(tr('Сохраните или отмените текущую заметку перед открытием другой'))
                    self.raise_note_dialog(dialog)
                    return
                dialog.close()
            if self.controller:
                self.controller.pause()
            self.user_transport_changed()
            for request, (target, clip_id) in self._note_open_requests.items():
                if target is parent and clip_id == clip['id']:
                    self._last_note_request = request
                    return
            request = self.voice.note_for_clip(clip["id"])
            self._note_open_requests[request] = (parent, clip['id'])
            self._last_note_request = request

    def raise_note_dialog(self, dialog):
        if dialog.isMinimized():
            dialog.showNormal()
        elif not dialog.isVisible():
            dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        dialog.text.setFocus(Qt.FocusReason.OtherFocusReason)

    def note_dialog_finished(self, dialog):
        if self._note_dialog is dialog:
            self._note_dialog = None

    def begin_voice(self, clip_id, lease):
        if sys.platform == "darwin":
            app, permission = QCoreApplication.instance(), QMicrophonePermission()
            status = app.checkPermission(permission)
            if status == Qt.PermissionStatus.Undetermined:
                if not self._mic_permission_pending:
                    self._mic_permission_pending = True
                    epoch = self._voice_epoch
                    def resume(result):
                        self._mic_permission_pending = False
                        if not self._clip_closing and self._voice_epoch == epoch:
                            if result.status() == Qt.PermissionStatus.Granted:
                                self.begin_voice(clip_id, lease)
                            else:
                                self.voice_label.setText(tr("Разрешите доступ к микрофону в настройках системы или добавьте текстовую заметку."))
                    app.requestPermission(permission, self, resume)
                return
            if status == Qt.PermissionStatus.Denied:
                self.voice_label.setText(tr("Разрешите доступ к микрофону в настройках системы или добавьте текстовую заметку."))
                return
        self.voice.record(clip_id, lease)

    def refresh_voice_controls(self):
        if not self.voice or not hasattr(self, "voice_stop_button"):
            return
        busy = self.voice.busy
        self.voice_stop_button.setEnabled(busy and not self._clip_closing)
        self.voice_cancel_button.setEnabled(busy and not self._clip_closing)
        can_choose = not busy and not self._clip_closing and self.clip_feature.ready
        self.device_combo.setEnabled(can_choose)
        self.device_refresh.setEnabled(can_choose)
        self.clip_panel.record_button.setEnabled(bool(self.clip_panel.selected()) and not busy and not self._clip_closing)
        self.clip_panel.backup_button.setEnabled(self.clip_feature.ready and not busy and not self._clip_closing)
        self.clip_panel.set_media_pause(tr("записываем голос") if busy else
                                        tr("распознаём заметку") if self.voice.job else "")

    def save_voice_settings(self, *args):
        if not self.voice or not self.clip_feature.ready:
            return
        values = dict(self.voice.config, automatic=self.auto_voice.isChecked(), device_id=self.device_combo.currentData() or "")
        self.voice.save_settings(values)

    def apply_voice_config(self):
        values = self.voice.config
        self.auto_voice.blockSignals(True)
        self.auto_voice.setChecked(values["automatic"])
        self.auto_voice.blockSignals(False)
        device_id = values.get("device_id", "")
        index = self.device_combo.findData(device_id)
        if index < 0:
            self.device_combo.addItem(tr("Выбранный микрофон"), device_id)
            index = self.device_combo.count() - 1
        self.device_combo.setCurrentIndex(index)
        self.voice_label.setToolTip(values.get("model_path", ""))

    def choose_speech_model(self):
        if self.voice.busy:
            self.voice_label.setText(tr("Сначала завершите голосовую запись"))
            return
        path = QFileDialog.getExistingDirectory(self, tr("Папка Whisper с manifest.json"), self.voice.config.get("model_path", ""))
        if path:
            values = dict(self.voice.config, model_path=path)
            self.voice.save_settings(values)

    def speech_model_help(self):
        if self.voice.busy:
            self.voice_label.setText(tr("Сначала завершите голосовую запись"))
            return
        SpeechModelHelpDialog(self.voice.config.get("model_path", ""), self).open()

    def request_microphones(self):
        try:
            self.voice.devices()
            self.voice_label.setText(tr("Ищем микрофоны…"))
        except (RuntimeError, ValueError, OSError) as error:
            self.voice_label.setText(str(error))

    def edit_dictionary(self):
        if self.voice.busy:
            self.voice_label.setText(tr("Сначала завершите голосовую запись"))
            return
        from freestyle_video_player.domain.notes import trick_language
        dialog = DictionaryDialog(self.voice.dictionary, self, trick_language(self.voice.note_settings))
        self._dictionary_dialog = dialog
        dialog.save_requested.connect(lambda value: setattr(dialog, "request", self.voice._submit("dictionary_import", "save_dictionary", value)))
        dialog.finished.connect(lambda result: setattr(self, "_dictionary_dialog", None))
        dialog.open()

    def edit_names(self, parent=None):
        """The kayaker names offered while typing, on the cards and to speech recognition."""
        from freestyle_video_player.ui.notes import NamesDialog
        if self._names_dialog:
            self._names_dialog.raise_()
            return self._names_dialog
        dialog = self._names_dialog = NamesDialog(parent or getattr(self, "_multicam_window", None) or self)

        def save(value):
            try:
                dialog.request = self.voice.save_names(value)
            except (RuntimeError, ValueError) as error:
                dialog.saving = False
                dialog.buttons.setEnabled(True)
                dialog.status.setText(str(error))
        dialog.save_requested.connect(save)
        dialog.finished.connect(lambda result: setattr(self, "_names_dialog", None))
        try:
            dialog.request = self.voice.names()
        except (RuntimeError, ValueError) as error:
            dialog.status.setText(str(error))
        dialog.open()
        return dialog

    def edit_note_settings(self):
        if not self.clip_feature.ready or self._clip_closing:
            return
        if self._note_settings_dialog:
            self._note_settings_dialog.raise_()
            return
        dialog = self._note_settings_dialog = NoteSettingsDialog(self.voice.note_settings, getattr(self, "_multicam_window", None) or self)
        def save(values):
            try:
                dialog.request = self.voice.save_note_settings(values)
            except (RuntimeError, ValueError) as error:
                dialog.saving = False
                dialog.buttons.setEnabled(True)
                dialog.status.setText(str(error))
        dialog.save_requested.connect(save)
        dialog.finished.connect(lambda result: setattr(self, "_note_settings_dialog", None))
        dialog.open()

    def dictionary_file(self, export):
        if self.voice.busy:
            self.voice_label.setText(tr("Сначала завершите голосовую запись"))
            return
        if export:
            path, _ = QFileDialog.getSaveFileName(self, tr("Экспорт словаря"), "tricks.json", "JSON (*.json)")
        else:
            path, _ = QFileDialog.getOpenFileName(self, tr("Импорт словаря"), "", "JSON (*.json)")
        if path:
            self.voice._submit("dictionary_export" if export else "dictionary_import",
                               "export_dictionary" if export else "import_dictionary", path)

    def voice_clip_committed(self, event):
        lease = self._voice_pending.pop(event["request_id"], None)
        if lease and self.voice and not self.voice.unsaved_audio and self.auto_voice.isChecked() and not self.voice.busy and not self._clip_closing and lease["epoch"] == self._voice_epoch and self.controller.state.generation == lease["generation"]:
            self.begin_voice(event["clip_id"], lease)

    def poll_voice(self):
        if not self.voice:
            return
        for event in self.voice.poll():
            kind = event["kind"]
            multicam = getattr(self, "_multicam_window", None)
            if multicam:
                multicam.consume_voice(event)
            if self._note_dialog:
                self._note_dialog.consume(event)
            if self._note_settings_dialog:
                self._note_settings_dialog.consume(event)
            if self._names_dialog:
                self._names_dialog.consume(event)
            if self._dictionary_dialog and event.get("request_id") == self._dictionary_dialog.request:
                if kind == "dictionary_saved":
                    self._dictionary_dialog.saving = False
                    self._dictionary_dialog.accept()
                elif kind == "voice_error":
                    self._dictionary_dialog.saving = False
                    self._dictionary_dialog.buttons.setEnabled(True)
                    self._dictionary_dialog.status.setText(event["message"])
            if kind == "dictionary_saved":
                self.voice_label.setText(event["message"])
            if kind in ("voice_state", "voice_message", "voice_error"):
                if event.get("model"):
                    self.need_model(event["model"], again=False)
                if kind == 'voice_error':
                    pending = self._note_open_requests.pop(event.get('request_id'), None)
                    if pending:
                        target = pending[0]
                        if target is self or target is multicam:
                            target.statusBar().showMessage(event['message'])
                self.voice_label.setText(event["message"])
                if kind == "voice_state":
                    self.voice_label.setStyleSheet("color:#ff8585" if event["state"] == "recording" else "")
                    if event["state"] == "idle":
                        self.voice_level.setValue(0)
                    if event["state"] == "recording":
                        self.statusBar().showMessage(tr("Микрофон готов — говорите"))
            elif kind == "voice_close_error":
                self._clip_closing = self._voice_shutdown_started = False
                self.processing.closing = False
                self.voice.closing = False
                self.centralWidget().setEnabled(True)
                self.clip_dock.setEnabled(True)
                self.voice_label.setText(tr("Аудио не сохранено: ") + event["message"])
            elif kind == "capture_level":
                self.voice_level.setValue(round(event["level"] * 100))
            elif kind == "resume":
                lease = event["lease"]
                if lease.get("multicam"):
                    if multicam:
                        multicam.voice_resume(lease)
                    continue
                if lease["playing"] and lease["epoch"] == self._voice_epoch and self.controller and self.controller.state.generation == lease["generation"] and not self._clip_closing:
                    if self.controller.state.properties.get("eof-reached"):
                        if self.playlist_index + 1 < len(self.playlist_items):
                            self.advance_file(1, automatic=True)
                    else:
                        self.controller.play()
            elif kind == "note_open":
                request = event.get('request_id')
                pending = self._note_open_requests.pop(request, None)
                if pending and (request != self._last_note_request or self._clip_closing):
                    continue
                parent = pending[0] if pending else (multicam or self)
                if parent is not self and (parent is not multicam or parent._closing):
                    continue
                if parent is multicam and not multicam.legacy_source:
                    multicam.note_panel.load(event["note"])  # the review window edits notes in its side panel
                    continue
                if self._note_dialog:
                    self.raise_note_dialog(self._note_dialog)
                    continue
                dialog = NoteDialog(event["note"], self.voice, parent)
                self._note_dialog = dialog
                dialog.finished.connect(lambda result, target=dialog: self.note_dialog_finished(target))
                dialog.open()
                self.raise_note_dialog(dialog)
            elif kind == "devices":
                selected = self.device_combo.currentData()
                self.device_combo.apply_devices(event["devices"], selected if selected is not None else self.voice.config.get("device_id", ""))
                self.voice_label.setText(tr('Микрофонов: {v0}').format(v0=len(event['devices'])))
            elif kind == "voice_settings":
                self.apply_voice_config()
                self.voice_label.setText(tr("Настройки голоса сохранены"))
            elif kind == "note_settings":
                self.voice_label.setText(tr("Настройки заметок сохранены"))
        self.refresh_voice_controls()

    def voice_before_close(self):
        if not self.voice:
            return True
        if not self._voice_shutdown_started:
            self._voice_shutdown_started = True
            self.voice.shutdown()
        return self.voice.ready_to_close
