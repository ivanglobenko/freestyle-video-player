"""Initial transport UI. Clip/voice/library features arrive in later increments."""

from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QAbstractSpinBox, QFrame, QHBoxLayout, QKeySequenceEdit, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPushButton, QSlider, QStackedWidget, QVBoxLayout, QWidget,
    QPlainTextEdit, QTextEdit, QScrollArea,
)

from freestyle_video_player.adapters.mpv import MpvPlayer
from freestyle_video_player.application.diagnostics import Diagnostics
from freestyle_video_player.application.player import Phase, PlayerController, PlayerEvent
from freestyle_video_player.application.settings import DEFAULT_SHORTCUTS, SettingsStore
from freestyle_video_player.ui.clip_window import CLIP_ACTION_NAMES, ClipWindowMixin
from freestyle_video_player.ui.playlist_window import PlaylistWindowMixin
from freestyle_video_player.ui.voice_window import VOICE_ACTION_NAMES, VoiceWindowMixin


ACTION_NAMES = {
    "open": "Открыть видео", "play_pause": "Воспроизведение / пауза",
    "back": "Назад на 3 секунды", "forward": "Вперёд на 3 секунды",
    "step_back": "Предыдущий кадр", "step_forward": "Следующий кадр",
    "fullscreen": "Полный экран", "leave_fullscreen": "Выйти из полного экрана",
}
ACTION_NAMES.update(CLIP_ACTION_NAMES)
ACTION_NAMES.update(VOICE_ACTION_NAMES)
ACTION_NAMES.update({"next_file": "Следующая запись", "previous_file": "Предыдущая запись"})

INPUT_WIDGETS = (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox, QComboBox)


def normalize_shortcuts(values):
    result, occupied = {}, {}
    for name in DEFAULT_SHORTCUTS:
        sequence = QKeySequence(values.get(name, ""))
        key = sequence.toString(QKeySequence.SequenceFormat.PortableText)
        if values.get(name) and sequence.isEmpty():
            raise ValueError(f"Не удалось прочитать сочетание: {ACTION_NAMES[name]}")
        if sequence.count() > 1:
            raise ValueError("Используйте одно сочетание для каждого действия")
        if key and key.casefold() in occupied:
            raise ValueError(f"Сочетание {key} уже назначено: {ACTION_NAMES[occupied[key.casefold()]]}")
        if key:
            occupied[key.casefold()] = name
        result[name] = key
    return result


def clock_text(seconds):
    if seconds is None:
        return "--:--"
    total = max(0, int(seconds))
    hours, rest = divmod(total, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


class ShortcutDialog(QDialog):
    def __init__(self, values, parent):
        super().__init__(parent)
        self.setWindowTitle("Горячие клавиши")
        self.setStyleSheet(STYLE)
        self.setMinimumWidth(490)
        layout = QVBoxLayout(self)
        hint = QLabel("Слева — действие. Справа выберите поле и нажмите нужное сочетание.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        contents = QWidget()
        contents.setObjectName("shortcutContents")
        form = QFormLayout(contents)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.fields = {}
        self.labels = {}
        for action, label in ACTION_NAMES.items():
            description = QLabel(label)
            description.setWordWrap(True)
            description.setMinimumWidth(200)
            description.setMaximumWidth(300)
            field = QKeySequenceEdit(QKeySequence(values[action]))
            field.setMinimumWidth(150)
            field.setMaximumSequenceLength(1)
            field.setAccessibleName(label)
            description.setBuddy(field)
            form.addRow(description, field)
            self.labels[action] = description
            self.fields[action] = field
        scroll = QScrollArea()
        scroll.setObjectName("shortcutScroll")
        scroll.viewport().setObjectName("shortcutViewport")
        scroll.setWidgetResizable(True)
        scroll.setWidget(contents)
        layout.addWidget(scroll, 1)
        self.resize(640, 660)
        reset = QPushButton("Вернуть стандартные")
        reset.clicked.connect(self.reset)
        layout.addWidget(reset)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Сохранить")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        buttons.accepted.connect(self.validate)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def reset(self):
        for name, field in self.fields.items():
            field.setKeySequence(QKeySequence(DEFAULT_SHORTCUTS[name]))

    def values(self):
        return normalize_shortcuts({name: field.keySequence().toString(QKeySequence.SequenceFormat.PortableText)
                                    for name, field in self.fields.items()})

    def validate(self):
        try:
            self.values()
        except ValueError as error:
            QMessageBox.warning(self, "Проверьте сочетания", str(error))
            return
        self.accept()


STYLE = """
QMainWindow, QDialog { background: #141a22; color: #edf2f7; }
QWidget { font-family: 'Segoe UI', sans-serif; font-size: 13px; color: #edf2f7; }
QLabel#brand { color: #71d8c0; font-size: 11px; font-weight: 700; letter-spacing: 3px; }
QLabel#heading { font-size: 25px; font-weight: 600; }
QLabel#muted, QLabel#file { color: #9cabbc; }
QLabel#messageTitle { font-size: 22px; font-weight: 600; }
QLabel#messageDetail { color: #a9b6c6; font-size: 14px; }
QFrame#screen { background: #090d12; border: 1px solid #293544; border-radius: 10px; }
QFrame#video { background: black; border: none; }
QPushButton { background: #253140; border: 1px solid #344456; border-radius: 7px; padding: 10px 16px; }
QPushButton:hover { background: #334458; }
QPushButton:disabled { color: #637184; background: #1b2430; border-color: #293544; }
QPushButton#primary { background: #59c9ad; color: #10221e; border: none; font-weight: 600; }
QPushButton#primary:hover { background: #7adbc3; }
QPushButton#play { min-width: 118px; background: #edf2f7; color: #17202a; font-weight: 600; }
QPushButton#play:disabled { background: #253140; color: #637184; }
QSlider::groove:horizontal { height: 5px; background: #344456; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #59c9ad; border-radius: 2px; }
QSlider::handle:horizontal { background: #d9f8ee; border: none; width: 13px; margin: -4px 0; border-radius: 6px; }
QComboBox, QKeySequenceEdit, QDoubleSpinBox { background: #253140; color: #edf2f7; border: 1px solid #344456; padding: 8px; border-radius: 5px; }
QComboBox QAbstractItemView { background: #253140; color: #edf2f7; }
QLineEdit, QPlainTextEdit, QTableWidget { background: #1b2531; color: #edf2f7; border: 1px solid #344456; border-radius: 5px; padding: 6px; selection-background-color: #35665b; }
QWidget#shortcutContents, QWidget#shortcutViewport { background: #141a22; }
QScrollArea#shortcutScroll { background: #141a22; border: 1px solid #344456; }
QHeaderView::section { background: #253140; color: #edf2f7; padding: 6px; border: none; }
QProgressBar { background: #253140; border: 1px solid #344456; border-radius: 3px; max-height: 12px; }
QProgressBar::chunk { background: #59c9ad; border-radius: 2px; }
QMenuBar { background: #141a22; color: #a9b6c6; }
QMenu { background: #253140; color: #edf2f7; padding: 6px; }
QMenu::item:selected { background: #334458; }
QStatusBar { background: #10161e; color: #9cabbc; }
"""


class PlayerWindow(VoiceWindowMixin, PlaylistWindowMixin, ClipWindowMixin, QMainWindow):
    def __init__(self, settings_dir: Path, library=None, hwdec="auto", backend_factory=MpvPlayer,
                 enable_clips=True, restore_session=True, capture_factory=None):
        super().__init__()
        self.setWindowTitle("Freestyle Video Player · Прототип")
        self.resize(1180, 820)
        self.setMinimumSize(780, 570)
        self.setStyleSheet(STYLE)
        self.store = SettingsStore(settings_dir)
        self.diagnostics = Diagnostics()
        self.controller = None
        self.backend = None
        self._factory, self._library, self._hwdec = backend_factory, library, hwdec
        self._was_maximized = False
        self._last_view = None
        self._shortcuts = []
        self.opened_sources = set()
        self._build()
        self.setup_clips(settings_dir, enable_clips, restore_session)
        self.setup_playlist(enable_clips)
        self.setup_voice(enable_clips, capture_factory)
        QApplication.instance().installEventFilter(self)
        try:
            self.bindings = normalize_shortcuts(self.store.load())
        except (OSError, ValueError) as error:
            self.bindings = dict(DEFAULT_SHORTCUTS)
            self.statusBar().showMessage(f"Настройки не загружены: {error}")
        self._bind_shortcuts()
        self._attach_backend()
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(10)
        self.timer.timeout.connect(self._tick)
        self.timer.start()

    def _build(self):
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(28, 24, 28, 20)
        layout.setSpacing(16)
        header = QHBoxLayout()
        heading = QVBoxLayout()
        brand = QLabel("FREESTYLE")
        brand.setObjectName("brand")
        title = QLabel("Просмотр тренировки")
        title.setObjectName("heading")
        heading.addWidget(brand)
        heading.addWidget(title)
        header.addLayout(heading)
        header.addStretch()
        self.open_button = QPushButton("Открыть видео…")
        self.open_button.setObjectName("primary")
        self.open_button.clicked.connect(self.choose_file)
        header.addWidget(self.open_button)
        layout.addLayout(header)
        self.file_label = QLabel("Файл не выбран")
        self.file_label.setObjectName("file")
        layout.addWidget(self.file_label)
        screen = QFrame()
        screen.setObjectName("screen")
        screen_layout = QVBoxLayout(screen)
        screen_layout.setContentsMargins(1, 1, 1, 1)
        self.pages = QStackedWidget()
        screen_layout.addWidget(self.pages)
        welcome = QWidget()
        welcome_layout = QVBoxLayout(welcome)
        welcome_layout.setContentsMargins(50, 40, 50, 40)
        welcome_layout.addStretch()
        self.message_title = QLabel("Начните с записи тренировки")
        self.message_title.setObjectName("messageTitle")
        self.message_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.message_detail = QLabel("Откройте видео, чтобы перейти к просмотру")
        self.message_detail.setObjectName("messageDetail")
        self.message_detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.message_detail.setWordWrap(True)
        welcome_layout.addWidget(self.message_title)
        welcome_layout.addSpacing(12)
        welcome_layout.addWidget(self.message_detail)
        welcome_layout.addStretch()
        self.pages.addWidget(welcome)
        self.surface = QFrame()
        self.surface.setObjectName("video")
        self.surface.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.surface.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors)
        self.pages.addWidget(self.surface)
        layout.addWidget(screen, 1)
        time_row = QHBoxLayout()
        self.time_label = QLabel("00:00 / --:--")
        self.time_label.setObjectName("muted")
        self.time_label.setMinimumWidth(150)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 10000)
        self.slider.setEnabled(False)
        self.slider.sliderReleased.connect(self._scrub_released)
        time_row.addWidget(self.time_label)
        time_row.addWidget(self.slider, 1)
        layout.addLayout(time_row)
        controls = QHBoxLayout()
        self.buttons = {}
        for name, label in (("step_back", "|‹"), ("back", "−3 с"), ("play_pause", "Смотреть"),
                            ("forward", "+3 с"), ("step_forward", "›|")):
            button = QPushButton(label)
            if name == "play_pause":
                button.setObjectName("play")
            button.clicked.connect(lambda checked=False, action=name: self.run_action(action))
            button.setEnabled(False)
            self.buttons[name] = button
            controls.addWidget(button)
        controls.addStretch()
        speed_label = QLabel("Скорость")
        speed_label.setObjectName("muted")
        controls.addWidget(speed_label)
        self.speed = QComboBox()
        for value in (0.25, 0.5, 0.75, 1, 1.25, 1.5, 2, 4, 8):
            self.speed.addItem(f"{value:g}×", value)
        self.speed.setCurrentIndex(3)
        self.speed.currentIndexChanged.connect(self._speed_changed)
        controls.addWidget(self.speed)
        fullscreen = QPushButton("Полный экран")
        fullscreen.clicked.connect(self.toggle_fullscreen)
        controls.addWidget(fullscreen)
        layout.addLayout(controls)
        self.media_info = QLabel("Обычный просмотр")
        self.media_info.setObjectName("muted")
        layout.addWidget(self.media_info)
        file_menu = self.menuBar().addMenu("Файл")
        file_menu.addAction("Открыть видео…", self.choose_file)
        file_menu.addAction("Выбрать libmpv…", self.choose_library)
        file_menu.addSeparator()
        file_menu.addAction("Закрыть", self.close)
        settings_menu = self.menuBar().addMenu("Настройки")
        settings_menu.addAction("Горячие клавиши…", self.edit_shortcuts)
        self.statusBar().showMessage("Готово к просмотру")

    def _attach_backend(self):
        try:
            self.backend = self._factory(int(self.surface.winId()), library=self._library, hwdec=self._hwdec)
            self.controller = PlayerController(self.backend)
            self.message_title.setText("Начните с записи тренировки")
            self.message_detail.setText("Откройте видео, чтобы перейти к просмотру")
            self.statusBar().showMessage("Готово к просмотру")
            self.open_button.setEnabled(True)
        except (RuntimeError, OSError) as error:
            self.backend = self.controller = None
            self.pages.setCurrentIndex(0)
            self.message_title.setText("Не удалось запустить видеодвижок")
            self.message_detail.setText(str(error))
            self.statusBar().showMessage("Укажите libmpv в меню «Файл»")
            self.open_button.setEnabled(False)

    def choose_library(self):
        path, _ = QFileDialog.getOpenFileName(self, "Выберите библиотеку libmpv", "",
                                              "libmpv (*.dll *.so *.so.2 *.dylib);;Все файлы (*)")
        if not path:
            return
        if self.backend:
            self.backend.close()
        self._library = path
        self._attach_backend()
        self._render()

    def choose_file(self):
        if self.voice and self.voice.busy:
            self.voice.stop("file_changed")
        if self.controller is None:
            self.choose_library()
            if self.controller is None:
                return
        paths, _ = QFileDialog.getOpenFileNames(self, "Открыть записи тренировки", "",
            "Видео (*.mp4 *.mov *.mts *.m2ts *.ts *.mkv *.avi *.webm *.m4v);;Все файлы (*)")
        if paths:
            self.open_files(paths)

    def open_media(self, path, clip_bound=False, queued=False):
        if self.controller is None:
            return
        try:
            self.user_transport_changed()
            if self.voice and self.voice.busy and not clip_bound:
                self.voice.stop("file_changed")
            if self.clip_feature and not clip_bound:
                payload = self.checkpoint_payload()
                if payload:
                    self.clip_feature.checkpoint(payload["position"], payload["speed"], payload["retro"])
            self.controller.open(path)
            if not queued and not clip_bound:
                self.single_file_queue(path)
            if not clip_bound:
                self.clip_open(path)
            self.opened_sources.add(self.controller.state.path)
            self.file_label.setText(Path(path).name)
            self.file_label.setToolTip(str(path))
            self.pages.setCurrentIndex(1)
            self.statusBar().showMessage("Открываем запись…")
        except (RuntimeError, ValueError, OSError) as error:
            self.controller.handle(PlayerEvent("error", self.controller.state.generation, str(error)))
        self._render()

    def run_action(self, action, from_shortcut=False):
        if from_shortcut and isinstance(QApplication.focusWidget(), INPUT_WIDGETS) and action not in ("voice_stop", "voice_cancel"):
            return
        if action in VOICE_ACTION_NAMES:
            self.voice_action(action)
            return
        if action in ("next_file", "previous_file"):
            if self.clip_feature:
                self.advance_file(1 if action == "next_file" else -1)
            return
        if action in CLIP_ACTION_NAMES:
            self.clip_action(action)
            self._render()
            return
        if action == "open":
            self.choose_file()
        elif action == "fullscreen":
            self.toggle_fullscreen()
        elif action == "leave_fullscreen":
            if self.isFullScreen():
                self.toggle_fullscreen()
        elif self.controller:
            try:
                self.user_transport_changed()
                self._clip_interacted = True
                if action == "play_pause":
                    self.controller.toggle_pause()
                elif action in ("back", "forward"):
                    self.controller.seek_relative(-3 if action == "back" else 3)
                elif action in ("step_back", "step_forward"):
                    self.controller.step(-1 if action == "step_back" else 1)
            except (RuntimeError, ValueError) as error:
                self.statusBar().showMessage(str(error))
        self._render()

    def _speed_changed(self):
        if self.controller:
            try:
                self.user_transport_changed()
                self._clip_interacted = True
                self.controller.set_speed(self.speed.currentData())
            except RuntimeError as error:
                self.statusBar().showMessage(str(error))

    def _scrub_released(self):
        if self.controller and self.controller.state.duration:
            try:
                self.user_transport_changed()
                self._clip_interacted = True
                self.controller.seek(self.slider.value() / 10000 * self.controller.state.duration)
            except RuntimeError as error:
                self.statusBar().showMessage(str(error))

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.showMaximized() if self._was_maximized else self.showNormal()
        else:
            self._was_maximized = self.isMaximized()
            self.showFullScreen()

    def _bind_shortcuts(self):
        for shortcut in self._shortcuts:
            shortcut.setEnabled(False)
            shortcut.deleteLater()
        self._shortcuts = []
        for name, key in self.bindings.items():
            if not key:
                continue
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setAutoRepeat(name in ("back", "forward", "step_back", "step_forward"))
            shortcut.activated.connect(lambda action=name: self.run_action(action, from_shortcut=True))
            self._shortcuts.append(shortcut)
        for name, button in self.buttons.items():
            text = ACTION_NAMES[name]
            if self.bindings[name]:
                text += f" ({self.bindings[name]})"
            if name.startswith("step_"):
                text += ". Шаг видеодвижка; точность на исходных кадрах ещё проверяется."
            button.setToolTip(text)

    def edit_shortcuts(self):
        if self.voice and self.voice.busy:
            self.statusBar().showMessage("Сначала завершите голосовую запись")
            return
        dialog = ShortcutDialog(self.bindings, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            values = dialog.values()
            try:
                if self.clip_feature:
                    self.clip_feature.save_shortcuts(values)
                    self.statusBar().showMessage("Сохраняем горячие клавиши…")
                    return
                self.store.save(values)
            except (OSError, RuntimeError) as error:
                QMessageBox.warning(self, "Настройки не сохранены", str(error))
                return
            self.bindings = values
            self._bind_shortcuts()

    def _tick(self):
        self.diagnostics.tick()
        if self.controller:
            try:
                for event in self.controller.poll():
                    self.diagnostics.record(event)
                    if event.kind == "command_error":
                        self.statusBar().showMessage(str(event.value["message"]))
            except (RuntimeError, OSError) as error:
                self.controller.handle(PlayerEvent("error", self.controller.state.generation, str(error)))
        self._render()
        self.poll_clips()
        self.poll_voice()
        self.poll_playlist()
        if self._clip_closing and self.clip_feature and not self.clip_feature.closing and not self.clip_feature.closed and self.voice_before_close():
            self.clip_feature.close(self.checkpoint_payload())

    def eventFilter(self, watched, event):
        # Accept the override so the editor receives the actual key, including spaces.
        # Merely ignoring a QShortcut callback would consume the user's typed text.
        if event.type() == QEvent.Type.ShortcutOverride and isinstance(watched, INPUT_WIDGETS):
            if watched.window() is self:
                if self.voice and self.voice.busy:
                    key = QKeySequence(event.keyCombination()).toString(QKeySequence.SequenceFormat.PortableText)
                    for action in ("voice_stop", "voice_cancel"):
                        if key and key == self.bindings[action]:
                            self.voice_action(action)
                            event.accept()
                            return True
                event.accept()
                return True
        return super().eventFilter(watched, event)

    def _render(self):
        self.refresh_clip_controls()
        if not self.controller:
            for button in self.buttons.values():
                button.setEnabled(False)
            self.slider.setEnabled(False)
            return
        state = self.controller.state
        for button in self.buttons.values():
            button.setEnabled(self.controller.can_control)
        self.buttons["play_pause"].setText("Пауза" if state.desired_playing else "Смотреть")
        self.time_label.setText(f"{clock_text(state.position)} / {clock_text(state.duration)}")
        self.slider.setEnabled(self.controller.can_control and bool(state.duration))
        if state.duration and not self.slider.isSliderDown():
            self.slider.setValue(round(10000 * min(1, state.position / state.duration)))
        if state.phase == Phase.ERROR:
            self.pages.setCurrentIndex(0)
            self.message_title.setText("Не удалось открыть запись")
            self.message_detail.setText(state.error)
        elif state.path is not None:
            self.pages.setCurrentIndex(1)
        if state.phase != self._last_view:
            self._last_view = state.phase
            labels = {Phase.EMPTY: "Готово к просмотру", Phase.LOADING: "Открываем запись…",
                      Phase.PAUSED: "На паузе", Phase.PLAYING: "Воспроизведение",
                      Phase.SEEKING: "Переход…", Phase.ENDED: "Конец записи", Phase.ERROR: state.error}
            self.statusBar().showMessage(labels[state.phase])
        properties = state.properties
        width, height = properties.get("video-params/w"), properties.get("video-params/h")
        codec, hwdec = properties.get("video-codec"), properties.get("hwdec-current")
        details = [f"{width} × {height}"] if width and height else []
        if codec:
            details.append(str(codec))
        if hwdec:
            details.append("CPU" if hwdec == "no" else f"Ускорение: {hwdec}")
        self.media_info.setText("  ·  ".join(details) or "Обычный просмотр")

    def closeEvent(self, event):
        if self.close_clips(event):
            return
        self.timer.stop()
        QApplication.instance().removeEventFilter(self)
        if self.backend:
            self.backend.close()
        super().closeEvent(event)
