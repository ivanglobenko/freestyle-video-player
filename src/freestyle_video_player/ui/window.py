"""Transport window with asynchronous clips, voice and processing workflows."""

from freestyle_video_player.application.i18n import tr

from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QActionGroup, QKeySequence, QShortcut
from PySide6 import QtWidgets as NativeWidgets
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QDockWidget, QFileDialog, QFormLayout,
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
from freestyle_video_player.ui.processing_window import ProcessingWindowMixin
from freestyle_video_player.ui.fullscreen import FullscreenWindowMixin
from freestyle_video_player.ui.onboarding import OnboardingWindowMixin
from freestyle_video_player.ui.models_window import ModelsWindowMixin
from freestyle_video_player.application.i18n import LANGUAGES, language, load_language, save_language, set_language
from freestyle_video_player.ui.localized_widgets import bind_menu_bar, translate_qt, translate_widgets, QStatusBar
from freestyle_video_player.ui.video_surface import make_video_surface

from freestyle_video_player.ui.localized_widgets import QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame, QLabel, QLineEdit, QMainWindow, QPlainTextEdit, QPushButton, QTextEdit, QWidget


ACTION_NAMES = {
    "open": tr("Открыть видео"), "play_pause": tr("Воспроизведение / пауза"),
    "back": tr("Назад на 3 секунды"), "forward": tr("Вперёд на 3 секунды"),
    "step_back": tr("Предыдущий кадр"), "step_forward": tr("Следующий кадр"),
    "fullscreen": tr("Полный экран"), "leave_fullscreen": tr("Выйти из полного экрана"),
}
ACTION_NAMES.update(CLIP_ACTION_NAMES)
ACTION_NAMES.update(VOICE_ACTION_NAMES)
ACTION_NAMES.update({"next_file": tr("Следующая запись"), "previous_file": tr("Предыдущая запись")})
ACTION_NAMES['toggle_secondary'] = tr('Второй ракурс (две камеры)')

INPUT_WIDGETS = (NativeWidgets.QLineEdit, NativeWidgets.QTextEdit, NativeWidgets.QPlainTextEdit, QAbstractSpinBox, NativeWidgets.QComboBox)


def normalize_shortcuts(values):
    result, occupied = {}, {}
    for name in DEFAULT_SHORTCUTS:
        sequence = QKeySequence(values.get(name, DEFAULT_SHORTCUTS[name]))
        key = sequence.toString(QKeySequence.SequenceFormat.PortableText)
        if values.get(name) and sequence.isEmpty():
            raise ValueError(tr('Не удалось прочитать сочетание: {v0}').format(v0=ACTION_NAMES[name]))
        if sequence.count() > 1:
            raise ValueError(tr("Используйте одно сочетание для каждого действия"))
        if key and key.casefold() in occupied:
            if name not in values:
                key = ''  # A new default must not displace an older custom key.
            else:
                raise ValueError(tr('Сочетание {v0} уже назначено: {v1}').format(v0=key, v1=ACTION_NAMES[occupied[key.casefold()]]))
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
        self.setWindowTitle(tr("Горячие клавиши"))
        self.setStyleSheet(STYLE)
        self.setMinimumWidth(490)
        layout = QVBoxLayout(self)
        hint = QLabel(tr("Слева — действие. Справа выберите поле и нажмите нужное сочетание."))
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
        reset = QPushButton(tr("Вернуть стандартные"))
        reset.clicked.connect(self.reset)
        layout.addWidget(reset)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText(tr("Сохранить"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("Отмена"))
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
            QMessageBox.warning(self, tr("Проверьте сочетания"), str(error))
            return
        self.accept()


STYLE = """
QMainWindow, QDialog { background: #141a22; color: #edf2f7; }
QWidget { font-family: 'Segoe UI', sans-serif; font-size: 13px; color: #edf2f7; }
QLabel#brand { color: #71d8c0; font-size: 25px; font-weight: 700; letter-spacing: 3px; }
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
QListWidget { background:#141a22; border:1px solid #344456; }
QListWidget::item { padding:6px; }
QListWidget::item:selected { background:#253b42; }
QStatusBar { background: #10161e; color: #9cabbc; }
QWidget[tourTarget="true"], QPushButton#primary[tourTarget="true"] { border: 2px solid #71d8c0; border-radius: 5px; }
"""


class PlayerWindow(ModelsWindowMixin, OnboardingWindowMixin, FullscreenWindowMixin, ProcessingWindowMixin, VoiceWindowMixin, PlaylistWindowMixin, ClipWindowMixin, QMainWindow):
    def __init__(self, settings_dir: Path, library=None, hwdec="auto", backend_factory=MpvPlayer,
                 enable_clips=True, restore_session=True, capture_factory=None, show_onboarding=True,
                 unified=True):
        """``unified``: recordings open as sessions in the review area (one or
        two cameras). Without the library the classic single-file view stays."""
        super().__init__()
        self.unified = bool(unified and enable_clips)
        self._review_restore = restore_session
        self._review_started = False
        self._review_chrome = None
        self._queued_paths = []
        self.multicam_button = None
        self._settings_dir = Path(settings_dir)
        set_language(load_language(settings_dir))
        translate_qt(QApplication.instance(), language())
        self.setWindowTitle("Freestyle Video Player")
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
        self._multicam_window = None
        self.opened_sources = set()
        self.setup_fullscreen()
        self._build()
        self.setup_clips(settings_dir, enable_clips, restore_session and not self.unified)
        self.setup_playlist(enable_clips)
        self.setup_voice(enable_clips, capture_factory)
        self.setup_processing(enable_clips)
        file_menu = self.menuBar().actions()[0].menu()
        if self.unified:
            first = file_menu.actions()[1]
            file_menu.insertAction(first, file_menu.addAction(tr("Найти исходник…"),
                                   lambda: self._multicam_window and self._multicam_window.choose_source()))
            file_menu.insertAction(first, file_menu.addAction(tr("Новая сессия двух камер…"), self.new_camera_session))
            file_menu.insertAction(first, file_menu.addAction(tr("Резервная копия библиотеки…"), self.backup_library))
            self.set_review_chrome(True)
        elif enable_clips:
            self.multicam_button = QPushButton(tr("Две камеры…"))
            self.multicam_button.clicked.connect(self.open_multicam)
            self.open_button.parentWidget().layout().insertWidget(self.open_button.parentWidget().layout().count() - 1, self.multicam_button)
            file_menu.addAction(tr("Две камеры…"), self.open_multicam)
        QApplication.instance().installEventFilter(self)
        try:
            self.bindings = normalize_shortcuts(self.store.load())
        except (OSError, ValueError) as error:
            self.bindings = dict(DEFAULT_SHORTCUTS)
            self.statusBar().showMessage(tr('Настройки не загружены: {v0}').format(v0=error))
        self._bind_shortcuts()
        self.setup_onboarding(enable_clips, show_onboarding)
        self.setup_models(settings_dir, enable_clips, show_onboarding)
        self._attach_backend()
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(10)
        self.timer.timeout.connect(self._tick)
        self.timer.start()

    def _build(self):
        bind_menu_bar(self)
        self.setStatusBar(QStatusBar(self))
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(28, 24, 28, 20)
        layout.setSpacing(16)
        header_widget = self.header_widget = QWidget()
        header = QHBoxLayout(header_widget)
        header.setContentsMargins(0, 0, 0, 0)
        brand = QLabel("FREESTYLE")
        brand.setObjectName("brand")
        header.addWidget(brand)
        header.addStretch()
        self.open_button = QPushButton(tr("Открыть видео…"))
        self.open_button.setObjectName("primary")
        self.open_button.clicked.connect(self.choose_file)
        header.addWidget(self.open_button)
        layout.addWidget(header_widget)
        self.file_label = QLabel(tr("Файл не выбран"))
        self.file_label.setObjectName("file")
        layout.addWidget(self.file_label)
        screen = self.video_screen = QFrame()
        screen.setObjectName("screen")
        screen_layout = QVBoxLayout(screen)
        screen_layout.setContentsMargins(1, 1, 1, 1)
        self.pages = QStackedWidget()
        screen_layout.addWidget(self.pages)
        welcome = QWidget()
        welcome_layout = QVBoxLayout(welcome)
        welcome_layout.setContentsMargins(50, 40, 50, 40)
        welcome_layout.addStretch()
        self.message_title = QLabel(tr("Начните с записи тренировки"))
        self.message_title.setObjectName("messageTitle")
        self.message_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.message_detail = QLabel(tr("Откройте видео, чтобы перейти к просмотру"))
        self.message_detail.setObjectName("messageDetail")
        self.message_detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.message_detail.setWordWrap(True)
        welcome_layout.addWidget(self.message_title)
        welcome_layout.addSpacing(12)
        welcome_layout.addWidget(self.message_detail)
        welcome_layout.addStretch()
        self.pages.addWidget(welcome)
        self.surface = make_video_surface()
        self.surface.setObjectName("video")
        if hasattr(self.surface, "render_error"):
            self.surface.render_error.connect(self.surface_error)
        self.surface.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.pages.addWidget(self.surface)
        layout.addWidget(screen, 1)
        time_widget = QWidget()
        time_row = QHBoxLayout(time_widget)
        time_row.setContentsMargins(0, 0, 0, 0)
        self.time_label = QLabel("00:00 / --:--")
        self.time_label.setObjectName("muted")
        self.time_label.setMinimumWidth(150)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 10000)
        self.slider.setEnabled(False)
        self.slider.sliderReleased.connect(self._scrub_released)
        time_row.addWidget(self.time_label)
        time_row.addWidget(self.slider, 1)
        layout.addWidget(time_widget)
        controls_widget = QWidget()
        controls = QHBoxLayout(controls_widget)
        controls.setContentsMargins(0, 0, 0, 0)
        self.buttons = {}
        for name, label in (("step_back", "|‹"), ("back", tr("−3 с")), ("play_pause", tr("Смотреть")),
                            ("forward", tr("+3 с")), ("step_forward", "›|")):
            button = QPushButton(label)
            if name == "play_pause":
                button.setObjectName("play")
            button.clicked.connect(lambda checked=False, action=name: self.run_action(action))
            button.setEnabled(False)
            self.buttons[name] = button
            controls.addWidget(button)
        controls.addStretch()
        speed_label = QLabel(tr("Скорость"))
        speed_label.setObjectName("muted")
        controls.addWidget(speed_label)
        self.speed = QComboBox()
        for value in (0.25, 0.5, 0.75, 1, 1.25, 1.5, 2, 4, 8):
            self.speed.addItem(f"{value:g}×", value)
        self.speed.setCurrentIndex(3)
        self.speed.currentIndexChanged.connect(self._speed_changed)
        controls.addWidget(self.speed)
        fullscreen = QPushButton(tr("Полный экран"))
        fullscreen.clicked.connect(self.toggle_fullscreen)
        controls.addWidget(fullscreen)
        layout.addWidget(controls_widget)
        self.media_info = QLabel(tr("Обычный просмотр"))
        self.media_info.setObjectName("muted")
        layout.addWidget(self.media_info)
        file_menu = self.menuBar().addMenu(tr("Файл"))
        file_menu.addAction(tr("Открыть видео…"), self.choose_file)
        file_menu.addAction(tr("Выбрать libmpv…"), self.choose_library)
        file_menu.addSeparator()
        file_menu.addAction(tr("Закрыть"), self.close)
        settings_menu = self.settings_menu = self.menuBar().addMenu(tr("Настройки"))
        settings_menu.addAction(tr("Горячие клавиши…"), self.edit_shortcuts)
        self.language_menu = settings_menu.addMenu(tr("Язык / Language / Idioma"))
        group = self._language_group = QActionGroup(self)
        self.language_actions = {}
        for code, title in LANGUAGES.items():
            action = self.language_menu.addAction(title)
            action.setCheckable(True)
            action.setChecked(code == language())
            group.addAction(action)
            action.triggered.connect(lambda checked=False, value=code: self.change_language(value))
            self.language_actions[code] = action
        self.statusBar().showMessage(tr("Готово к просмотру"))

    def change_language(self, code):
        try:
            save_language(self._settings_dir, code)
        except OSError as error:
            self.statusBar().showMessage(str(error))
            self.language_actions[language()].setChecked(True)
            return
        set_language(code)
        if self.voice and not self.voice.note_settings_customized:
            from freestyle_video_player.domain.notes import note_settings
            self.voice.note_settings = note_settings()
        translate_qt(QApplication.instance(), code)
        translate_widgets()
        self._last_view = None
        self._recording_osd = None
        self._render()
        if self._note_dialog:
            self._note_dialog.apply_policy()
        if self._dictionary_dialog:
            self._dictionary_dialog.table.setHorizontalHeaderLabels([str(tr("Трюк")), str(tr("Варианты через запятую"))])

    def _attach_backend(self):
        try:
            embedded = hasattr(self.surface, "attach_player")
            self.backend = self._factory(None if embedded else int(self.surface.winId()), library=self._library, hwdec=self._hwdec)
            self.controller = PlayerController(self.backend)
            if embedded:
                self.surface.attach_player(self.backend)
            self.message_title.setText(tr("Начните с записи тренировки"))
            self.message_detail.setText(tr("Откройте видео, чтобы перейти к просмотру"))
            self.statusBar().showMessage(tr("Готово к просмотру"))
            self.open_button.setEnabled(True)
        except (RuntimeError, OSError) as error:
            if self.backend:
                self.backend.close()
            self.backend = self.controller = None
            self.pages.setCurrentIndex(0)
            self.message_title.setText(tr("Не удалось запустить видеодвижок"))
            self.message_detail.setText(str(error))
            self.statusBar().showMessage(tr("Укажите libmpv в меню «Файл»"))
            self.open_button.setEnabled(False)

    def surface_error(self, message):
        if self.controller:
            self.controller.handle(PlayerEvent("error", self.controller.state.generation, message))
            self._render()

    def choose_library(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("Выберите библиотеку libmpv"), "",
                                              tr("libmpv (*.dll *.so *.so.2 *.dylib);;Все файлы (*)"))
        if not path:
            return
        if self.backend:
            self.backend.close()
        self._library = path
        self._attach_backend()
        self._render()

    def review_mode(self):
        return bool(self.unified or self._multicam_window)

    def set_review_chrome(self, active):
        """Hide the classic transport, clip toolbars and docks around the review area."""
        if active and self._review_chrome is None:
            layout = self.centralWidget().layout()
            widgets = [layout.itemAt(index).widget() for index in range(layout.count())]
            widgets = [widget for widget in widgets if widget is not None and widget not in (self.header_widget, self.video_screen)]
            widgets += self.findChildren(QDockWidget)
            if self.multicam_button:
                widgets.append(self.multicam_button)
            self._review_chrome = [(widget, widget.isHidden()) for widget in widgets]
            for widget in widgets:
                widget.hide()
        elif not active and self._review_chrome is not None:
            for widget, hidden in self._review_chrome:
                widget.setVisible(not hidden)
            self._review_chrome = None

    def classic_fallback(self):
        """The library could not open: keep plain viewing available."""
        if self.unified and not self._multicam_window:
            self.unified = False
            self.set_review_chrome(False)
            self._bind_shortcuts()

    def open_videos(self, paths):
        paths = [str(path) for path in paths]
        if self._multicam_window:
            self._multicam_window.open_paths(paths)
        elif self.unified:
            self._queued_paths = paths
            self.statusBar().showMessage(tr("Открываем библиотеку…"))
        elif len(paths) > 1:
            self.open_files(paths)
        elif paths:
            self.open_media(paths[0])

    def new_camera_session(self):
        if self._multicam_window:
            self._multicam_window.files(True)

    def review_closed(self, window):
        if self._multicam_window is window:
            self._multicam_window = None
            if not self.unified:
                self.set_review_chrome(False)
            self._last_view = None
            self._bind_shortcuts()

    def tour_target(self, name):
        review = self._multicam_window
        if review:
            mapping = {"file_queue": review.sessions, "menuBar": review.analyze_button,
                       "processing_label": review.analysis_status, "activity_mode": review.activity_mode,
                       "activity_status": review.activity_status, "mark_in_button": review.in_button,
                       "mark_out_button": review.out_button, "retro_button": review.retro_button,
                       "auto_voice": review.auto_voice, "note_edit_target": review.action_buttons["note"],
                       "note_record_target": review.action_buttons["record"], "export_target": review.action_buttons["export"]}
            if name in mapping:
                return mapping[name]
        widget = getattr(self, name, None)
        return widget() if callable(widget) else widget

    def changeEvent(self, event):
        super().changeEvent(event)
        review = getattr(self, "_multicam_window", None)
        if event.type() == QEvent.Type.WindowStateChange and review:
            review.window_state_changed()

    def choose_file(self):
        if self.voice and self.voice.busy:
            self.voice.stop("file_changed")
        if self.review_mode():
            if self.controller is None:
                self.choose_library()
                if self.controller is None:
                    return
            paths, _ = QFileDialog.getOpenFileNames(self, tr("Открыть записи тренировки"), "",
                tr("Видео (*.mp4 *.mov *.mts *.m2ts *.ts *.mkv *.avi *.webm *.m4v);;Все файлы (*)"))
            if paths:
                self.open_videos(paths)
            return
        if self.controller is None:
            self.choose_library()
            if self.controller is None:
                return
        paths, _ = QFileDialog.getOpenFileNames(self, tr("Открыть записи тренировки"), "",
            tr("Видео (*.mp4 *.mov *.mts *.m2ts *.ts *.mkv *.avi *.webm *.m4v);;Все файлы (*)"))
        if paths:
            self.open_files(paths)

    def open_multicam(self):
        if not self.clip_feature or not self.clip_feature.ready or not self.controller:
            self.statusBar().showMessage(tr("Дождитесь открытия библиотеки"))
            return
        if self._multicam_window:
            self.pages.setCurrentWidget(self._multicam_window)
            return
        if self.voice.busy or self._voice_pending:
            self.statusBar().showMessage(tr("Сначала завершите текущую голосовую заметку"))
            return
        from freestyle_video_player.ui.multicam_window import MulticamWindow
        self.user_transport_changed()
        self.controller.pause()
        paths, self._queued_paths = self._queued_paths, []
        restore, self._review_restore = self._review_restore, True
        window = self._multicam_window = MulticamWindow(self, restore=restore, paths=paths)
        self.pages.addWidget(window)
        self.pages.setCurrentWidget(window)
        self.set_review_chrome(True)
        self._bind_shortcuts()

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
            self.statusBar().showMessage(tr("Открываем запись…"))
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

    def _bind_shortcuts(self):
        for shortcut in self._shortcuts:
            shortcut.setEnabled(False)
            shortcut.deleteLater()
        self._shortcuts = []
        for name, key in self.bindings.items():
            # The review area handles every action while it is shown.
            if not key or name == 'toggle_secondary' or self._multicam_window:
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
                text += tr(". Шаг видеодвижка; точность на исходных кадрах ещё проверяется.")
            button.setToolTip(text)
        if self._multicam_window:
            self._multicam_window.bind_shortcuts()

    def edit_shortcuts(self):
        if self.voice and self.voice.busy:
            self.statusBar().showMessage(tr("Сначала завершите голосовую запись"))
            return
        dialog = ShortcutDialog(self.bindings, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            values = dialog.values()
            try:
                if self.clip_feature:
                    self.clip_feature.save_shortcuts(values)
                    self.statusBar().showMessage(tr("Сохраняем горячие клавиши…"))
                    return
                self.store.save(values)
            except (OSError, RuntimeError) as error:
                QMessageBox.warning(self, tr("Настройки не сохранены"), str(error))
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
                        if (event.generation == self.controller.state.generation and
                                event.value.get("kind") == "recording_status" and self.isFullScreen()):
                            self.toggle_fullscreen()
                        self.statusBar().showMessage(str(event.value["message"]))
                    elif event.kind == "video_double_click" and event.generation == self.controller.state.generation:
                        self.video_double_click("mpv")
                    elif event.kind == 'video_focus' and event.generation == self.controller.state.generation:
                        if self.isActiveWindow() and QApplication.activeModalWidget() is None:
                            from freestyle_video_player.ui.video_surface import focus_video_surface
                            focus_video_surface(self.surface)
            except (RuntimeError, OSError) as error:
                self.controller.handle(PlayerEvent("error", self.controller.state.generation, str(error)))
        self._render()
        self.poll_clips()
        self.poll_voice()
        self.poll_playlist()
        self.poll_processing()
        self.poll_models()
        if (self.unified and not self._review_started and not self._multicam_window and self.clip_feature
                and self.clip_feature.ready and not self._clip_closing and self.controller):
            self._review_started = True
            self.open_multicam()
        self.refresh_recording_osd()
        if self._clip_closing and self.clip_feature and not self.clip_feature.closing and not self.clip_feature.closed and self.voice_before_close() and self.processing.shutdown():
            self.clip_feature.close(self.checkpoint_payload())

    def eventFilter(self, watched, event):
        if (event.type() == QEvent.Type.MouseButtonDblClick and not self._multicam_window and
                watched in (getattr(self, "surface", None), getattr(self, "video_screen", None)) and
                event.button() == Qt.MouseButton.LeftButton):
            self.video_double_click("qt")
            event.accept()
            return True
        # Accept the override so the editor receives the actual key, including spaces.
        # Merely ignoring a QShortcut callback would consume the user's typed text.
        if event.type() == QEvent.Type.ShortcutOverride and isinstance(watched, INPUT_WIDGETS):
            if watched.window() is self:
                key = QKeySequence(event.keyCombination()).toString(QKeySequence.SequenceFormat.PortableText)
                # Function keys can enter fullscreen even if a speed/duration
                # control has focus; ordinary editor characters stay local.
                if Qt.Key.Key_F1 <= event.key() <= Qt.Key.Key_F35:
                    for action in ("fullscreen", "leave_fullscreen"):
                        if key == self.bindings[action]:
                            self.run_action(action)
                            event.accept()
                            return True
                if self.voice and self.voice.busy:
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
        self.refresh_recording_osd()
        if not self.controller:
            for button in self.buttons.values():
                button.setEnabled(False)
            self.slider.setEnabled(False)
            return
        state = self.controller.state
        for button in self.buttons.values():
            button.setEnabled(self.controller.can_control)
        self.buttons["play_pause"].setText(tr("Пауза") if state.desired_playing else tr("Смотреть"))
        self.time_label.setText(f"{clock_text(state.position)} / {clock_text(state.duration)}")
        self.slider.setEnabled(self.controller.can_control and bool(state.duration))
        if state.duration and not self.slider.isSliderDown():
            self.slider.setValue(round(10000 * min(1, state.position / state.duration)))
        if self.review_mode():
            pass  # The classic engine is idle; the review area owns the screen.
        elif state.phase == Phase.ERROR:
            self.pages.setCurrentIndex(0)
            self.message_title.setText(tr("Не удалось открыть запись"))
            self.message_detail.setText(state.error)
        elif state.path is not None:
            self.pages.setCurrentIndex(1)
        if state.phase != self._last_view and not self.review_mode():
            self._last_view = state.phase
            labels = {Phase.EMPTY: tr("Готово к просмотру"), Phase.LOADING: tr("Открываем запись…"),
                      Phase.PAUSED: tr("На паузе"), Phase.PLAYING: tr("Воспроизведение"),
                      Phase.SEEKING: tr("Переход…"), Phase.ENDED: tr("Конец записи"), Phase.ERROR: state.error}
            self.statusBar().showMessage(labels[state.phase])
        properties = state.properties
        width, height = properties.get("video-params/w"), properties.get("video-params/h")
        codec, hwdec = properties.get("video-codec"), properties.get("hwdec-current")
        details = [f"{width} × {height}"] if width and height else []
        if codec:
            details.append(str(codec))
        if hwdec:
            details.append("CPU" if hwdec == "no" else tr('Ускорение: {v0}').format(v0=hwdec))
        self.media_info.setText("  ·  ".join(details) or tr("Обычный просмотр"))

    def closeEvent(self, event):
        if self._multicam_window:
            self._multicam_window._close_parent = True
            if not self._multicam_window.close():
                event.ignore()
                return
        if self._onboarding_dialog:
            self._onboarding_dialog.reject()
        if self.close_clips(event):
            return
        self.timer.stop()
        self.close_models()
        QApplication.instance().removeEventFilter(self)
        if self.backend:
            self.backend.close()
        super().closeEvent(event)
