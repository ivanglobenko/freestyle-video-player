"""Settings → Models…: download the speech and detector models on demand."""

import json
from pathlib import Path
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QGridLayout, QHBoxLayout, QMessageBox, QProgressBar, QVBoxLayout

from freestyle_video_player.adapters import model_store
from freestyle_video_player.application.i18n import tr
from freestyle_video_player.application.models import ModelDownloads
from freestyle_video_player.ui.localized_widgets import QDialog, QLabel, QPushButton

PROMPT_FILE = "models-prompt.json"


def model_title(name):
    return {"whisper-small": tr("Распознавание речи (Whisper small)"),
            "yolo11s-seg": tr("Поиск каякера для автопропуска (YOLO11)")}.get(name, name)


def megabytes(value):
    return tr("{v0} МБ").format(v0=max(1, round(value / 1e6)))


def bundled_folder(name):
    base = getattr(sys, "_MEIPASS", None)
    folder = Path(base) / "models" / name if base else None
    return folder if folder and (folder / "manifest.json").is_file() else None


def bundled(name):
    return bundled_folder(name) is not None


class ModelsDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(tr("Модели"))
        layout = QVBoxLayout(self)
        intro = QLabel(tr("Модели работают локально, без сети. Загрузить их нужно один раз; файлы проверяются по контрольным суммам."))
        intro.setWordWrap(True)
        layout.addWidget(intro)
        grid = QGridLayout()
        self.states = {}
        for row, name in enumerate(model_store.catalog()):
            grid.addWidget(QLabel(model_title(name)), row, 0)
            grid.addWidget(QLabel(megabytes(model_store.download_size(name))), row, 1)
            self.states[name] = QLabel()
            grid.addWidget(self.states[name], row, 2)
        layout.addLayout(grid)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        layout.addWidget(self.progress)
        self.message = QLabel()
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        buttons = QHBoxLayout()
        self.download = QPushButton(tr("Скачать недостающие"))
        self.download.clicked.connect(self.window.download_models)
        self.cancel = QPushButton(tr("Отменить загрузку"))
        self.cancel.clicked.connect(self.window.models.cancel)
        close = QPushButton(tr("Закрыть"))
        close.clicked.connect(self.close)
        buttons.addWidget(self.download)
        buttons.addWidget(self.cancel)
        buttons.addStretch()
        buttons.addWidget(close)
        layout.addLayout(buttons)
        self.refresh()

    def refresh(self, message=None):
        models = self.window.models
        for name, label in self.states.items():
            if models.active == name:
                label.setText(tr("копируется в папку данных…") if models.copying else tr("загружается…"))
            elif models.installed(name):
                label.setText(tr("установлена"))
            elif bundled(name):
                label.setText(tr("встроена в установщик"))
            else:
                label.setText(tr("не загружена"))
        done, total = models.progress
        self.progress.setVisible(bool(models.active))
        self.progress.setValue(int(1000 * done / total) if total else 0)
        self.download.setEnabled(not models.active and bool(self.window.missing_models()))
        self.cancel.setEnabled(bool(models.active))
        if message is not None:
            self.message.setText(message)


class ModelsWindowMixin:
    def setup_models(self, data_dir, enabled, automatic):
        self.models = ModelDownloads(Path(data_dir) / "models")
        self._models_dialog = None
        self._models_prompt_file = Path(data_dir) / PROMPT_FILE
        # Ask only in installed builds; running from source keeps the menu entry.
        self._models_prompt = bool(enabled and automatic and getattr(sys, "frozen", False)
                                   and self.missing_models() and not self._models_prompt_dismissed())
        self._model_offer, self._models_offered = None, set()
        if enabled:
            self.settings_menu.addAction(tr("Модели…"), self.show_models)
        if enabled and getattr(sys, "frozen", False):
            # An offline installer keeps its models inside the application folder,
            # which the next installer replaces: keep a copy in the data folder.
            sources = {name: bundled_folder(name) for name in model_store.catalog() if bundled(name)}
            self.models.adopt({name: folder for name, folder in sources.items() if not self.models.installed(name)})

    def missing_models(self):
        return [name for name in self.models.missing() if not bundled(name)]

    def _models_prompt_dismissed(self):
        try:
            return bool(json.loads(self._models_prompt_file.read_text(encoding="utf-8")).get("dismissed"))
        except (OSError, ValueError):
            return False

    def _dismiss_models_prompt(self):
        try:
            self._models_prompt_file.parent.mkdir(parents=True, exist_ok=True)
            self._models_prompt_file.write_text(json.dumps({"dismissed": True}) + "\n", encoding="utf-8")
        except OSError:
            pass

    def show_models(self):
        if self._models_dialog:
            self._models_dialog.raise_()
            self._models_dialog.activateWindow()
            return
        dialog = self._models_dialog = ModelsDialog(self)
        dialog.destroyed.connect(lambda: setattr(self, "_models_dialog", None))
        dialog.show()

    def download_models(self):
        try:
            self.models.start(self.missing_models())
        except ValueError as error:
            self.statusBar().showMessage(str(error))
        if self._models_dialog:
            self._models_dialog.refresh(tr("Загрузка в фоне; можно продолжать работу."))

    def offer_models(self):
        self._models_prompt = False
        total = sum(model_store.download_size(name) for name in self.missing_models())
        box = QMessageBox(self)
        box.setWindowTitle(tr("Модели"))
        box.setText(tr("Для расшифровки заметок и автопропуска нужны локальные модели ({v0}). Скачать их сейчас?").format(v0=megabytes(total)))
        box.setInformativeText(tr("Без них плеер, клипы и запись заметок работают; загрузить модели можно позже: «Настройки → Модели…»."))
        now = box.addButton(tr("Скачать"), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(tr("Позже"), QMessageBox.ButtonRole.RejectRole)
        never = box.addButton(tr("Не спрашивать"), QMessageBox.ButtonRole.DestructiveRole)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

        def answered(button):
            if button is now:
                self.download_models()
                self.show_models()
            elif button is never:
                self._dismiss_models_prompt()
        box.buttonClicked.connect(answered)
        box.open()

    def need_model(self, name, again=True):
        """A feature needs a model that is not set: use one already on disk, else offer to download it.

        Returns True when a model was found and set, so the caller may retry.
        ``again=False`` asks at most once a session (automatic needs, such as each new voice note).
        """
        if self.models.installed(name) or bundled(name):
            self.use_downloaded_model(name, str(bundled_folder(name) or Path(self.models.root) / name))
            return True
        if not again and name in self._models_offered:
            return False
        self._models_offered.add(name)
        if self.models.active or self._model_offer:
            self.show_models()
            return False
        box = self._model_offer = QMessageBox(self)
        box.setWindowTitle(tr("Модели"))
        box.setText(tr("Нужна модель: {v0} ({v1}). Скачать её сейчас?").format(
            v0=model_title(name), v1=megabytes(model_store.download_size(name))))
        box.setInformativeText(tr("Модель загружается один раз и работает без сети. Записи и заметки уже сохранены."))
        now = box.addButton(tr("Скачать"), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(tr("Позже"), QMessageBox.ButtonRole.RejectRole)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.destroyed.connect(lambda: setattr(self, "_model_offer", None))

        def answered(button):
            if button is now:
                try:
                    self.models.start([name])
                except ValueError as error:
                    self.statusBar().showMessage(str(error))
                self.show_models()
        box.buttonClicked.connect(answered)
        box.open()
        return False

    def use_downloaded_model(self, name, path):
        """Point the feature at the new model unless the user chose a valid one."""
        if name == "whisper-small" and getattr(self, "voice", None):
            current = self.voice.config.get("model_path", "")
            if not current or not (Path(current) / "manifest.json").is_file():
                self.voice.save_settings(dict(self.voice.config, model_path=path))
        elif name == "yolo11s-seg" and getattr(self, "processing", None):
            current = self.processing.settings.get("model_path", "")
            if not current or not (Path(current) / "manifest.json").is_file():
                self.save_processing_setting("model_path", path)

    def poll_models(self):
        message = None
        for event in self.models.poll():
            if event["kind"] == "model_installed":
                self.use_downloaded_model(event["name"], event["path"])
                if not event.get("copied"):
                    message = tr("Модель установлена: {v0}").format(v0=model_title(event["name"]))
            elif event["kind"] == "model_error":
                message = model_title(event["name"]) + ": " + event["message"]
            elif event["kind"] == "model_cancelled":
                message = tr("Загрузка отменена; продолжится с того же места")
            if message:
                self.statusBar().showMessage(message)
        if self._models_dialog and (message or self.models.active):
            self._models_dialog.refresh(message)
        if (self._models_prompt and self.clip_feature and self.clip_feature.ready and self._onboarding_seen and not self._onboarding_dialog
                and QApplication.activeModalWidget() is None and self.isVisible()):
            self.offer_models()

    def close_models(self):
        self.models.close()
