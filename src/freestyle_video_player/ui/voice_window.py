"""Recording controls, pause lease, note editor and speech model configuration."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel,
                               QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout, QWidget)

from freestyle_video_player.application.voice import VoiceCoordinator
from freestyle_video_player.ui.notes import DictionaryDialog, NoteDialog

VOICE_ACTION_NAMES = {"voice_record": "Записать заметку к выбранному клипу", "voice_stop": "Завершить голосовую заметку",
                      "voice_cancel": "Отменить голосовую запись"}


class SpeechModelHelpDialog(QDialog):
    def __init__(self, model_path, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Подготовка модели речи")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(650, 390)
        layout = QVBoxLayout(self)
        for text in (
            "Распознавание реализовано. Для него отдельно нужна локальная модель Whisper (около 500 МБ). Записанные аудиозаметки уже сохранены.",
            "Один раз выполните эту команду в PowerShell из папки исходников проекта. Для подготовки требуется интернет; распознавание затем работает без сети.",
        ):
            label = QLabel(text)
            label.setWordWrap(True)
            layout.addWidget(label)
        command = QPlainTextEdit(r'.\.venv\Scripts\python.exe tools\prepare_speech_model.py --output ".\data\models\whisper-small"')
        command.setReadOnly(True)
        command.setMaximumHeight(85)
        layout.addWidget(command)
        for text in (
            "Затем: «Заметки → Выбрать модель речи…» → папка data/models/whisper-small с manifest.json. В сохранённой заметке нажмите «Распознать снова». Перезаписывать звук не нужно.",
            "Для portable exe можно подготовить модель на другом компьютере и перенести всю папку. При сборке включайте её параметром --speech-model.",
            "Выбранная папка: " + (model_path or "не указана"),
        ):
            label = QLabel(text)
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(label)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("Закрыть")
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class VoiceWindowMixin:
    def setup_voice(self, enabled, capture_factory=None):
        self.voice = VoiceCoordinator(self.clip_feature, capture_factory) if enabled else None
        self._voice_epoch = 0
        self._voice_pending = {}
        self._note_dialog = self._dictionary_dialog = None
        self._voice_shutdown_started = False
        if not enabled:
            return
        panel = QWidget()
        rows = QHBoxLayout(panel)
        rows.setContentsMargins(0, 0, 0, 0)
        self.auto_voice = QCheckBox("Голос после клипа")
        self.auto_voice.setChecked(True)
        self.auto_voice.toggled.connect(self.save_voice_settings)
        self.voice_label = QLabel("Голосовая заметка")
        self.voice_label.setWordWrap(True)
        self.voice_level = QProgressBar()
        self.voice_level.setRange(0, 100)
        self.voice_level.setMaximumWidth(90)
        self.voice_level.setTextVisible(False)
        self.voice_stop_button = QPushButton("Завершить")
        self.voice_cancel_button = QPushButton("Отменить запись")
        self.voice_stop_button.clicked.connect(lambda: self.voice.stop())
        self.voice_cancel_button.clicked.connect(lambda: self.voice.stop("cancel"))
        rows.addWidget(self.auto_voice)
        rows.addWidget(self.voice_label, 1)
        rows.addWidget(self.voice_level)
        rows.addWidget(self.voice_stop_button)
        rows.addWidget(self.voice_cancel_button)
        self.centralWidget().layout().insertWidget(self.centralWidget().layout().count() - 1, panel)
        self.clip_panel.record_button = QPushButton("Записать голосовую заметку")
        self.clip_panel.record_button.clicked.connect(lambda: self.voice_action("voice_record"))
        self.clip_panel.layout().insertWidget(self.clip_panel.layout().count() - 3, self.clip_panel.record_button)
        menu = self.menuBar().addMenu("Заметки")
        menu.addAction("Выбрать модель речи…", self.choose_speech_model)
        menu.addAction("Как подготовить модель речи…", self.speech_model_help)
        menu.addAction("Обновить список микрофонов", self.request_microphones)
        menu.addAction("Повторить сохранение аудио", lambda: self.voice.retry_audio())
        self.device_combo = QComboBox()
        self.device_combo.addItem("Микрофон по умолчанию", "")
        self.device_combo.setMaximumWidth(250)
        self.device_combo.activated.connect(self.save_voice_settings)
        # Device selection remains visible and does not open a microphone by itself.
        rows.insertWidget(1, self.device_combo)
        menu.addAction("Словарь трюков…", self.edit_dictionary)
        menu.addAction("Импорт словаря…", lambda: self.dictionary_file(False))
        menu.addAction("Экспорт словаря…", lambda: self.dictionary_file(True))
        self.refresh_voice_controls()

    def user_transport_changed(self):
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
                    raise ValueError("Сначала выберите клип")
                self.user_transport_changed()
                lease = self.voice_lease() if self.controller and self.controller.can_control else None
                if self.controller:
                    self.controller.pause()
                self.voice.record(clip["id"], lease)
        except (RuntimeError, ValueError, OSError) as error:
            self.statusBar().showMessage(str(error))

    def open_note(self, clip):
        if self.voice:
            if self.controller:
                self.controller.pause()
            self.user_transport_changed()
            self.voice.note_for_clip(clip["id"])

    def refresh_voice_controls(self):
        if not self.voice or not hasattr(self, "voice_stop_button"):
            return
        busy = self.voice.busy
        self.voice_stop_button.setEnabled(busy and not self._clip_closing)
        self.voice_cancel_button.setEnabled(busy and not self._clip_closing)
        self.clip_panel.record_button.setEnabled(bool(self.clip_panel.selected()) and not busy and not self._clip_closing)
        self.clip_panel.backup_button.setEnabled(self.clip_feature.ready and not busy and not self._clip_closing)
        self.clip_panel.set_media_pause("записываем голос" if busy else
                                        "распознаём заметку" if self.voice.job else "")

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
            self.device_combo.addItem("Выбранный микрофон", device_id)
            index = self.device_combo.count() - 1
        self.device_combo.setCurrentIndex(index)
        self.voice_label.setToolTip(values.get("model_path", ""))

    def choose_speech_model(self):
        if self.voice.busy:
            self.voice_label.setText("Сначала завершите голосовую запись")
            return
        path = QFileDialog.getExistingDirectory(self, "Папка Whisper с manifest.json", self.voice.config.get("model_path", ""))
        if path:
            values = dict(self.voice.config, model_path=path)
            self.voice.save_settings(values)

    def speech_model_help(self):
        if self.voice.busy:
            self.voice_label.setText("Сначала завершите голосовую запись")
            return
        SpeechModelHelpDialog(self.voice.config.get("model_path", ""), self).open()

    def request_microphones(self):
        try:
            self.voice.devices()
            self.voice_label.setText("Ищем микрофоны…")
        except (RuntimeError, ValueError, OSError) as error:
            self.voice_label.setText(str(error))

    def edit_dictionary(self):
        if self.voice.busy:
            self.voice_label.setText("Сначала завершите голосовую запись")
            return
        dialog = DictionaryDialog(self.voice.dictionary, self)
        self._dictionary_dialog = dialog
        dialog.save_requested.connect(lambda value: setattr(dialog, "request", self.voice._submit("dictionary_import", "save_dictionary", value)))
        dialog.finished.connect(lambda result: setattr(self, "_dictionary_dialog", None))
        dialog.open()

    def dictionary_file(self, export):
        if self.voice.busy:
            self.voice_label.setText("Сначала завершите голосовую запись")
            return
        if export:
            path, _ = QFileDialog.getSaveFileName(self, "Экспорт словаря", "tricks.json", "JSON (*.json)")
        else:
            path, _ = QFileDialog.getOpenFileName(self, "Импорт словаря", "", "JSON (*.json)")
        if path:
            self.voice._submit("dictionary_export" if export else "dictionary_import",
                               "export_dictionary" if export else "import_dictionary", path)

    def voice_clip_committed(self, event):
        lease = self._voice_pending.pop(event["request_id"], None)
        if lease and self.voice and not self.voice.unsaved_audio and self.auto_voice.isChecked() and not self.voice.busy and not self._clip_closing and lease["epoch"] == self._voice_epoch and self.controller.state.generation == lease["generation"]:
            self.voice.record(event["clip_id"], lease)

    def poll_voice(self):
        if not self.voice:
            return
        for event in self.voice.poll():
            kind = event["kind"]
            if self._note_dialog:
                self._note_dialog.consume(event)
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
                self.voice_label.setText(event["message"])
                if kind == "voice_state":
                    self.voice_label.setStyleSheet("color:#ff8585" if event["state"] == "recording" else "")
                    if event["state"] == "idle":
                        self.voice_level.setValue(0)
                    if event["state"] == "recording":
                        self.statusBar().showMessage("Микрофон готов — говорите")
            elif kind == "voice_close_error":
                self._clip_closing = self._voice_shutdown_started = False
                self.voice.closing = False
                self.centralWidget().setEnabled(True)
                self.clip_dock.setEnabled(True)
                self.voice_label.setText("Аудио не сохранено: " + event["message"])
            elif kind == "capture_level":
                self.voice_level.setValue(round(event["level"] * 100))
            elif kind == "resume":
                lease = event["lease"]
                if lease["playing"] and lease["epoch"] == self._voice_epoch and self.controller and self.controller.state.generation == lease["generation"] and not self._clip_closing:
                    if self.controller.state.properties.get("eof-reached"):
                        if self.playlist_index + 1 < len(self.playlist_items):
                            self.advance_file(1, automatic=True)
                    else:
                        self.controller.play()
            elif kind == "note_open":
                dialog = NoteDialog(event["note"], self.voice, self)
                self._note_dialog = dialog
                dialog.finished.connect(lambda result: setattr(self, "_note_dialog", None))
                dialog.open()
            elif kind == "devices":
                selected = self.voice.config.get("device_id", "")
                self.device_combo.clear()
                self.device_combo.addItem("Микрофон по умолчанию", "")
                for device in event["devices"]:
                    self.device_combo.addItem(device["name"], device["id"])
                if selected and self.device_combo.findData(selected) < 0:
                    self.device_combo.addItem("Выбранный микрофон недоступен", selected)
                self.device_combo.setCurrentIndex(max(0, self.device_combo.findData(selected)))
                self.voice_label.setText(f"Микрофонов: {len(event['devices'])}")
            elif kind == "voice_settings":
                self.apply_voice_config()
                self.voice_label.setText("Настройки голоса сохранены")
        self.refresh_voice_controls()

    def voice_before_close(self):
        if not self.voice:
            return True
        if not self._voice_shutdown_started:
            self._voice_shutdown_started = True
            self.voice.shutdown()
        return self.voice.ready_to_close
