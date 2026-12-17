"""Review of one recording or two synchronized cameras inside the main window.

A single recording is a session with one camera; a second camera is added to
the same session in place. Library, notes, voice and the export queue belong to
the main window (``owner``).
"""

from copy import deepcopy
from pathlib import Path
import time
from uuid import uuid4

from PySide6 import QtWidgets as NativeWidgets
from PySide6.QtCore import QEvent, QItemSelectionModel, QSize, Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QAbstractItemView, QAbstractSpinBox, QFileDialog,
    QHBoxLayout, QListWidget, QListWidgetItem, QMenu, QMessageBox, QSlider, QVBoxLayout)

from freestyle_video_player.application.i18n import tr
from freestyle_video_player.application.multicam import MulticamController
from freestyle_video_player.application.multicam_analysis import MulticamAnalysis
from freestyle_video_player.application.player import Phase, PlayerController
from freestyle_video_player.domain.clips import rational
from freestyle_video_player.application.worker_service import WorkerService
from freestyle_video_player.domain.multicam import (activity_navigation, bounds, clock_text, cut_spans, locate, recorded_cameras,
                                                    seconds, validate_project)
from freestyle_video_player.ui.export_status import ExportStatusPanel
from freestyle_video_player.ui.localized_widgets import (QCheckBox, QComboBox, QDoubleSpinBox,
    QLabel, QLineEdit, QPushButton, QWidget)
from freestyle_video_player.ui.alignment_view import AlignmentView
from freestyle_video_player.ui.multicam_dialogs import CameraFilesDialog
from freestyle_video_player.ui.multicam_stage import MulticamStage
from freestyle_video_player.ui.processing_window import AnalysisDialog
from freestyle_video_player.ui.voice_window import MicrophoneComboBox
from freestyle_video_player.ui.review_sources import ReviewSources
from freestyle_video_player.ui.review_thumbnails import ReviewThumbnails
from freestyle_video_player.ui.video_surface import focus_video_surface
from freestyle_video_player.workers.multicam import multicam_probe_main
from freestyle_video_player.workers.playlist import recording_order


class RecordingReader:
    """Reads duration, origin and camera time of chosen files off the UI thread."""

    def __init__(self):
        self.worker, self.token = None, None
        self.started = 0.

    @property
    def busy(self):
        return self.token is not None

    def read(self, paths):
        token = uuid4().hex
        if self.worker is None or self.worker.reported_dead:
            if self.worker:
                self.worker.close()
            self.worker = WorkerService(multicam_probe_main)
        self.started = time.monotonic()
        self.worker.request({"op": "probe", "token": token, "paths": list(paths)})
        self.token = token

    def poll(self):
        """Returns ``(items, errors)`` once a request finishes, else None."""
        if not self.worker or not self.busy:
            return None
        events = self.worker.poll()
        if not events and time.monotonic() - self.started >= 60:
            self.close()
            return [], [str(tr("Обработчик чтения не ответил за 60 секунд. Попробуйте открыть файл ещё раз."))]
        for event in events:
            if event["kind"] == "worker_error":
                self.close()
                return [], [event["message"]]
            if event.get("token") != self.token or event["kind"] == "camera_probe_started":
                self.started = time.monotonic()
                continue
            self.token = None
            if event["kind"] != "camera_files":
                return [], [event.get("message", "")]
            items = sorted(event["items"], key=recording_order)
            errors = [tr("Не удалось прочитать «{v0}»: {v1}").format(v0=Path(item["path"]).name, v1=item["message"])
                      for item in event.get("errors", [])]
            return items, errors
        return None

    def close(self):
        if self.worker:
            self.worker.close()
        self.worker, self.token = None, None


class MulticamWindow(QWidget):
    """The review area of the main window (the class keeps its historical name)."""

    def __init__(self, owner, restore=True, paths=None):
        super().__init__(owner)
        self.owner = owner
        self.bindings = owner.bindings
        self.identity = uuid4().hex
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.restore = restore
        self.reader = RecordingReader()
        self._queued_paths = list(paths or [])
        self._native_failed = False
        self.project, self.controller = None, None
        self.ports, self.pending, self.shortcuts = [], {}, []
        self.files_dialog = None
        self._alignment_view_state = None
        self.draft = None
        self._closed = self._closing = self._close_saved = self._close_parent = False
        self._failed_save = False
        self._unsaved_project = None
        self._last_checkpoint = 0.
        self._last_panel_update = 0.
        self._last_click = None
        self._osd = {}
        self.analysis = MulticamAnalysis(owner.clip_feature.external)
        self.analysis_dialog = None
        self._auto_fast = False
        self._last_activity_update = 0.
        self.queue = []
        self._queue_end = None
        self._native_single = False
        self._native_camera = None
        self._switching_output = False
        self._output_error = ''
        self.legacy_source = None
        self.source_files = ReviewSources(self)
        self.thumbnails = ReviewThumbnails(self)
        self.owner.image_loader.loaded.connect(self.legacy_image_loaded)
        self._build()
        self.cuts.itemSelectionChanged.connect(self.refresh_export_controls)
        self.refresh_export_controls()
        self.update_camera_controls()
        QApplication.instance().installEventFilter(self)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(20)
        QTimer.singleShot(0, self.attach_backends)
        self.submit("list", "multicam_projects")

    def statusBar(self):
        return self.owner.statusBar()

    def isFullScreen(self):
        return self.owner.isFullScreen()

    @property
    def cameras(self):
        return len(self.project["tracks"]) if self.project else 1

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(9, 9, 9, 9)
        self.header = QWidget()
        row = QHBoxLayout(self.header)
        row.setContentsMargins(0, 0, 0, 0)
        self.sessions = QComboBox()
        self.sessions.setMinimumWidth(160)
        self.sessions.setAccessibleName(tr("Записи и сессии"))
        self.sessions.activated.connect(lambda index: self.load_project(self.sessions.itemData(index)))
        row.addWidget(self.sessions, 1)
        self.add_camera_button = QPushButton(tr("Добавить камеру…"))
        self.add_camera_button.setToolTip(tr("Добавить записи второй камеры к этой сессии"))
        self.add_camera_button.clicked.connect(self.add_camera)
        self.relink_button = QPushButton(tr("Найти исходник…"))
        self.relink_button.clicked.connect(self.choose_source)
        self.relink_button.hide()
        row.addWidget(self.relink_button)
        self.files_button = QPushButton(tr("Файлы камер…"))
        self.files_button.clicked.connect(lambda: self.files(False))
        self.align_button = QPushButton(tr("Совместить камеры…"))
        self.align_button.clicked.connect(self.alignment)
        self.remove_camera_button = QPushButton(tr("Убрать камеру 2"))
        self.remove_camera_button.clicked.connect(self.remove_camera)
        for button in (self.add_camera_button, self.files_button, self.align_button, self.remove_camera_button):
            row.addWidget(button)
        layout.addWidget(self.header)
        self.view_bar = QWidget()
        self.view_bar.setObjectName('cameraViewBar')
        self.view_bar.setStyleSheet('QWidget#cameraViewBar {background:#17252b;border:1px solid #344c55;border-radius:5px;} '
            'QPushButton:checked {background:#236f64;color:white;border:1px solid #71d8c0;}')
        views = QHBoxLayout(self.view_bar)
        views.setContentsMargins(6, 4, 6, 4)
        self.one_view = QPushButton(tr('Один ракурс'))
        self.two_views = QPushButton(tr('Два ракурса'))
        for button in (self.one_view, self.two_views):
            button.setCheckable(True)
        self.view_group = NativeWidgets.QButtonGroup(self.view_bar)
        self.view_group.addButton(self.one_view)
        self.view_group.addButton(self.two_views)
        self.one_view.clicked.connect(lambda: self.secondary.setChecked(False))
        self.two_views.clicked.connect(lambda: self.secondary.setChecked(True))
        views.addWidget(self.one_view)
        views.addWidget(self.two_views)
        self.single_gpu = QCheckBox(tr('Ускорять один ракурс'))
        self.single_gpu.setToolTip(tr('Для одного ракурса использовать вывод обычного плеера. Для двух остаётся совместимый режим.'))
        self.single_gpu.toggled.connect(lambda: self.update_view_bar())
        views.addWidget(self.single_gpu)
        self.view_hint = QLabel(tr('Фрагменты сохраняются с обеих камер'))
        self.view_hint.setWordWrap(True)
        views.addWidget(self.view_hint, 1)
        self.note_view_button = QPushButton(tr('Заметка…'))
        self.note_view_button.clicked.connect(self.open_note)
        views.addWidget(self.note_view_button)
        self.export_all_view_button = QPushButton(tr('Экспортировать всё…'))
        self.export_all_view_button.clicked.connect(lambda: self.export(all_cuts=True))
        views.addWidget(self.export_all_view_button)
        self.fullscreen_view_button = QPushButton(tr('Полный экран'))
        self.fullscreen_view_button.clicked.connect(self.toggle_fullscreen)
        views.addWidget(self.fullscreen_view_button)
        layout.addWidget(self.view_bar)
        self.alignment_view = AlignmentView(self)
        self.alignment_view.finished.connect(self.finish_alignment)
        self.alignment_view.primary_changed.connect(self.alignment_primary)
        layout.addWidget(self.alignment_view.top)
        self.stage = MulticamStage()
        self.stage.double_clicked.connect(lambda: self.double_click("qt"))
        self.stage.pip_changed.connect(self.pip_changed)
        layout.addWidget(self.stage, 1)
        layout.addWidget(self.alignment_view.bottom)
        self.transport = QWidget()
        row = QHBoxLayout(self.transport)
        row.setContentsMargins(0, 0, 0, 0)
        self.transport_buttons = {}
        for name, title, action in (("step_back", "|‹", lambda: self.step(-1)), ("back", "−3", lambda: self.seek_delta(-3)),
                                    ("play_pause", tr("Воспроизведение / пауза"), self.toggle_play),
                                    ("forward", "+3", lambda: self.seek_delta(3)), ("step_forward", "›|", lambda: self.step(1))):
            button = QPushButton(title)
            button.clicked.connect(action)
            row.addWidget(button)
            self.transport_buttons[name] = button
        self.time = QLabel("00:00:00 / 00:00:00")
        row.addWidget(self.time)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setAccessibleName(tr("Шкала записи"))
        self.slider.sliderPressed.connect(self.scrub_start)
        self.slider.sliderReleased.connect(self.scrub_end)
        row.addWidget(self.slider, 1)
        self.speed = QComboBox()
        for value in (.25, .5, 1., 1.5, 2., 4., 8.):
            self.speed.addItem(f"{value:g}×", value)
        self.speed.setCurrentIndex(2)
        self.speed.activated.connect(lambda index: self.change_speed(self.speed.itemData(index)))
        row.addWidget(self.speed)
        full = QPushButton(tr("Полный экран"))
        full.clicked.connect(self.toggle_fullscreen)
        row.addWidget(full)
        layout.addWidget(self.transport)
        self.view_controls = QWidget()
        row = QHBoxLayout(self.view_controls)
        row.setContentsMargins(0, 0, 0, 0)
        self.secondary = QCheckBox(tr('Показывать второй ракурс'))
        self.secondary.setChecked(True)
        self.secondary.toggled.connect(self.change_secondary)
        row.addWidget(QLabel(tr("Размер второго видео")))
        self.pip_size = QSlider(Qt.Orientation.Horizontal)
        self.pip_size.setRange(15, 50)
        self.pip_size.setValue(28)
        self.pip_size.setMaximumWidth(140)
        self.pip_size.valueChanged.connect(self.resize_pip)
        self.pip_size.sliderReleased.connect(self.save_state)
        row.addWidget(self.pip_size)
        self.corner = QComboBox()
        for label, position in ((tr("Справа сверху"), (1, 0)), (tr("Слева сверху"), (0, 0)),
                                (tr("Справа снизу"), (1, 1)), (tr("Слева снизу"), (0, 1))):
            self.corner.addItem(label, position)
        self.corner.activated.connect(self.change_corner)
        row.addWidget(self.corner)
        self.sync_status = QLabel()
        self.sync_status.setWordWrap(True)
        row.addWidget(self.sync_status, 1)
        layout.addWidget(self.view_controls)
        self.activity_panel = QWidget()
        activity_layout = QVBoxLayout(self.activity_panel)
        activity_layout.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.activity_mode = QComboBox()
        for label, value in ((tr('Обычный просмотр'), 'normal'), (tr('Пустые участки: 8×'), 'speed'),
                             (tr('К следующему каякеру'), 'skip')):
            self.activity_mode.addItem(label, value)
        self.activity_mode.currentIndexChanged.connect(self.change_activity_mode)
        row.addWidget(self.activity_mode)
        self.analyze_button = QPushButton(tr('Анализ записи…'))
        self.analyze_button.clicked.connect(self.edit_camera_analysis)
        row.addWidget(self.analyze_button)
        model = QPushButton(tr('Выбрать модель…'))
        model.clicked.connect(self.owner.choose_detector)
        row.addWidget(model)
        self.cancel_analysis = QPushButton(tr('Отменить анализ'))
        self.cancel_analysis.clicked.connect(self.analysis.cancel)
        row.addWidget(self.cancel_analysis)
        self.activity_status = QLabel(tr('Обычный просмотр'))
        self.activity_status.setWordWrap(True)
        row.addWidget(self.activity_status, 1)
        activity_layout.addLayout(row)
        self.analysis_status = QLabel(tr('Автопропуск: анализ не запущен'))
        self.analysis_status.setWordWrap(True)
        details = QHBoxLayout()
        self.secondary.hide()
        details.addWidget(self.analysis_status, 1)
        activity_layout.addLayout(details)
        layout.addWidget(self.activity_panel)
        self.clip_controls = QWidget()
        row = QHBoxLayout(self.clip_controls)
        row.setContentsMargins(0, 0, 0, 0)
        self.in_button, self.out_button = QPushButton(tr("Начало")), QPushButton(tr("Конец"))
        self.in_button.clicked.connect(self.mark_in)
        self.out_button.clicked.connect(self.mark_out)
        row.addWidget(self.in_button)
        row.addWidget(self.out_button)
        self.in_label = QLabel(tr("IN не задан"))
        row.addWidget(self.in_label, 1)
        self.retro = QDoubleSpinBox()
        self.retro.setRange(1, 3600)
        self.retro.setValue(self.owner.retro_seconds.value())
        self.retro.setSuffix(" " + tr("с"))
        row.addWidget(self.retro)
        retro = self.retro_button = QPushButton(tr("Сохранить последние"))
        retro.clicked.connect(self.mark_retro)
        row.addWidget(retro)
        self.auto_voice = QCheckBox(tr("Голос после клипа"))
        self.auto_voice.setChecked(self.owner.auto_voice.isChecked())
        self.auto_voice.toggled.connect(self.owner.auto_voice.setChecked)
        self.owner.auto_voice.toggled.connect(self.auto_voice.setChecked)
        row.addWidget(self.auto_voice)
        layout.addWidget(self.clip_controls)
        self.cuts, self.cut_values = QListWidget(), {}
        self.cuts.setIconSize(QSize(96, 54))
        self.cuts.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.cuts.setMaximumHeight(130)
        self.cuts.itemDoubleClicked.connect(self.review_cut)
        self.cuts.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.cuts.customContextMenuRequested.connect(self.cuts_menu)
        delete_key = QShortcut(QKeySequence(QKeySequence.StandardKey.Delete), self.cuts)
        delete_key.setContext(Qt.ShortcutContext.WidgetShortcut)
        delete_key.activated.connect(self.delete_selected)
        layout.addWidget(self.cuts)
        self.actions = QWidget()
        row = QHBoxLayout(self.actions)
        row.setContentsMargins(0, 0, 0, 0)
        self.action_buttons = {}
        for name, label, callback in (("note", tr("Заметка и время…"), self.open_note),
                                      ("record", tr("Записать голосовую заметку"), self.record_selected),
                                      ("delete", tr("Удалить фрагмент"), self.delete_selected), ("undo", tr("Отменить последнее"), self.undo),
                                      ("export", tr("Экспортировать выбранные…"), self.export)):
            button = QPushButton(label)
            button.clicked.connect(callback)
            row.addWidget(button)
            self.action_buttons[name] = button
        self.export_all_button = QPushButton(tr('Экспортировать всё…'))
        self.export_all_button.setToolTip(tr('Все фрагменты текущей сессии'))
        self.export_all_button.clicked.connect(lambda: self.export(all_cuts=True))
        row.addWidget(self.export_all_button)
        layout.addWidget(self.actions)
        self.voice_row = QWidget()
        row = QHBoxLayout(self.voice_row)
        row.setContentsMargins(0, 0, 0, 0)
        self.microphone = MicrophoneComboBox()
        self.microphone.addItem(tr("Микрофон по умолчанию"), "")
        selected = self.owner.voice.config.get("device_id", "")
        if selected:
            self.microphone.addItem(self.owner.device_combo.currentText(), selected)
            self.microphone.setCurrentIndex(1)
        self.microphone.opening.connect(self.owner.request_microphones)
        self.microphone.activated.connect(self.choose_microphone)
        row.addWidget(self.microphone)
        self.voice_status = QLabel(tr("Голосовая заметка к выбранному фрагменту"))
        self.voice_status.setWordWrap(True)
        row.addWidget(self.voice_status, 1)
        for label, callback in ((tr("Завершить запись"), lambda: self.owner.voice.stop()),
                                (tr("Отменить запись"), lambda: self.owner.voice.stop("cancel")),
                                (tr("Настройки заметок…"), self.owner.edit_note_settings)):
            button = QPushButton(label)
            button.clicked.connect(callback)
            row.addWidget(button)
        self.retry_save = QPushButton(tr("Повторить сохранение"))
        self.retry_save.clicked.connect(self.retry_persistence)
        self.retry_save.hide()
        row.addWidget(self.retry_save)
        layout.addWidget(self.voice_row)
        self.export_panel = ExportStatusPanel(self)
        self.export_panel.cancel_requested.connect(self.owner.processing.cancel_exports)
        layout.addWidget(self.export_panel)
        self.chrome = [self.header, self.transport, self.view_controls, self.activity_panel, self.clip_controls, self.cuts, self.actions, self.voice_row, self.export_panel]
        self.bind_shortcuts()

    def bind_shortcuts(self):
        for shortcut in self.shortcuts:
            shortcut.setEnabled(False)
            shortcut.deleteLater()
        self.shortcuts = []
        self.bindings = dict(self.owner.bindings)
        self._shortcut_callbacks = {"play_pause": self.toggle_play, "back": lambda: self.seek_delta(-3), "forward": lambda: self.seek_delta(3),
            "step_back": lambda: self.step(-1), "step_forward": lambda: self.step(1),
            "next_file": lambda: self.adjacent_session(1), "previous_file": lambda: self.adjacent_session(-1),
            "fullscreen": self.toggle_fullscreen, "leave_fullscreen": lambda: self.toggle_fullscreen() if self.isFullScreen() else None,
            "mark_in": self.mark_in, "mark_out": self.mark_out, "mark_toggle": self.mark_toggle,
            "retro": self.mark_retro, "cancel_mark": self.cancel_mark, "undo": self.undo,
            'retro_10': lambda: self.retro.setValue(10), 'retro_20': lambda: self.retro.setValue(20),
            'retro_30': lambda: self.retro.setValue(30), 'toggle_secondary': self.secondary.toggle,
            'open': self.owner.choose_file,
            "voice_stop": lambda: self.owner.voice.stop(), "voice_cancel": lambda: self.owner.voice.stop("cancel"),
            "voice_record": self.record_selected}
        self._shortcut_keys = {}
        for action, callback in self._shortcut_callbacks.items():
            key = self.bindings.get(action)
            if not key:
                continue
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setAutoRepeat(action in ('back', 'forward', 'step_back', 'step_forward'))
            shortcut.activated.connect(lambda function=callback, name=action: self.shortcut(name, function))
            self.shortcuts.append(shortcut)
            self._shortcut_keys[QKeySequence(key).toString(QKeySequence.SequenceFormat.PortableText)] = action
        key = self.bindings.get('toggle_secondary', '')
        self.secondary.setToolTip(tr('Второй ракурс: {v0}. Фрагменты сохраняются с обеих камер.').format(v0=key or '—'))
        for name, button in self.transport_buttons.items():
            from freestyle_video_player.ui.window import ACTION_NAMES
            text = str(ACTION_NAMES[name])
            if self.bindings.get(name):
                text += f" ({self.bindings[name]})"
            button.setToolTip(text)
        self.one_view.setToolTip(self.secondary.toolTip())
        self.two_views.setToolTip(self.secondary.toolTip())

    @staticmethod
    def shortcut_editor(widget):
        # A closed, noneditable selector is a playback control. Text entry
        # (including the line editor inside a spinbox) keeps its ordinary keys.
        return (isinstance(widget, (NativeWidgets.QLineEdit, NativeWidgets.QTextEdit,
                    NativeWidgets.QPlainTextEdit, NativeWidgets.QAbstractSpinBox))
                or isinstance(widget, NativeWidgets.QComboBox) and widget.isEditable())

    def editor_shortcut(self, name, key):
        return ((name == 'fullscreen' and Qt.Key.Key_F1 <= key <= Qt.Key.Key_F35)
                or name == 'leave_fullscreen' and self.isFullScreen()
                or name in ('voice_stop', 'voice_cancel') and self.owner.voice.busy)

    def shortcut(self, name, function):
        if self._closed:
            return
        widget = QApplication.focusWidget()
        key = QKeySequence(self.bindings.get(name, ''))
        code = key[0].key() if not key.isEmpty() else 0
        if self.shortcut_editor(widget) and not self.editor_shortcut(name, code):
            return
        try:
            function()
        except (RuntimeError, ValueError, OSError) as error:
            self.statusBar().showMessage(str(error))

    def eventFilter(self, watched, event):
        if (self.alignment_view.active and event.type() in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress)
                and isinstance(watched, NativeWidgets.QWidget) and watched.window() is self.window()
                and event.key() == Qt.Key.Key_Escape):
            event.accept()
            if event.type() == QEvent.Type.KeyPress:
                self.finish_alignment(False)
            return True
        if (not self._closed and event.type() in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress)
                and isinstance(watched, NativeWidgets.QWidget) and watched.window() is self.window() and self.isVisible()):
            key = QKeySequence(event.keyCombination()).toString(QKeySequence.SequenceFormat.PortableText)
            action = self._shortcut_keys.get(key)
            editing = self.shortcut_editor(watched)
            if editing and (not action or not self.editor_shortcut(action, event.key())):
                if event.type() == QEvent.Type.ShortcutOverride:
                    event.accept()
                    return True
                return False
            if action:
                # Claim the key before selectors, sliders and lists consume
                # Space/arrows; perform the action only on its KeyPress.
                if event.type() == QEvent.Type.ShortcutOverride:
                    event.accept()
                    return True
                if not event.isAutoRepeat() or action in ('back', 'forward', 'step_back', 'step_forward'):
                    self.shortcut(action, self._shortcut_callbacks[action])
                return True
        return super().eventFilter(watched, event)

    def attach_backends(self):
        try:
            controllers = []
            for card in self.stage.cards:
                embedded = hasattr(card.surface, "attach_player")
                factory = self.owner._factory
                port = factory(None if embedded else int(card.surface.winId()), library=self.owner._library,
                               hwdec=self.owner._hwdec, **getattr(card.surface, "backend_options", {}))
                self.ports.append(port)
                controllers.append(PlayerController(port))
                if embedded:
                    card.surface.render_error.connect(self.backend_error)
                    card.surface.attach_player(port)
            self.controller = MulticamController(controllers)
            if self.project:
                self.controller.set_project(self.project)
        except (RuntimeError, OSError, AttributeError) as error:
            self.backend_error(str(error))

    def sync_output_mode(self):
        if not self.controller or self._switching_output or self._closing or self.owner.voice.busy:
            return
        automatic = self.cameras == 1 and not self._native_failed
        native = (self.single_gpu.isChecked() or automatic) and not self.secondary.isChecked() and not self.controller.aligning
        camera = self.stage.primary if native else None
        if native == self._native_single and camera == self._native_camera:
            return
        self._switching_output = True
        self._output_error = ''
        self.controller._freeze()
        try:
            self.recreate_output(native)
            self._native_single, self._native_camera = native, camera
        except (RuntimeError, ValueError, OSError, TypeError, AttributeError) as error:
            self.single_gpu.setChecked(False)
            self._native_failed = True
            self._native_single, self._native_camera = False, None
            self._output_error = ''
            try:
                self.recreate_output(False)
            except (RuntimeError, ValueError, OSError, TypeError, AttributeError) as fallback:
                self.controller.pause()
                self.controller.error = str(fallback)
            self.statusBar().showMessage(tr('Возвращён совместимый вывод: {v0}').format(v0=str(error)))
        finally:
            self._switching_output = False
        self.update_view_bar()

    def recreate_output(self, native):
        for port in self.ports:
            port.close()
        self.ports = []
        self.stage.replace_surfaces(native)
        controllers = []
        self._osd.clear()
        for card in self.stage.cards:
            embedded = hasattr(card.surface, 'attach_player')
            native_options = {'native_rendering': True} if native and not embedded else {}
            port = self.owner._factory(None if embedded else int(card.surface.winId()), library=self.owner._library,
                hwdec=self.owner._hwdec, **getattr(card.surface, 'backend_options', {}), **native_options)
            self.ports.append(port)
            controllers.append(PlayerController(port))
            if embedded:
                card.surface.render_error.connect(self.backend_error)
                card.surface.attach_player(port)
        if self._output_error:
            error, self._output_error = self._output_error, ''
            raise RuntimeError(error)
        self.controller.replace_controllers(controllers)

    def backend_error(self, message):
        if self._switching_output:
            self._output_error = message
            return
        if self._native_single:
            self.single_gpu.setChecked(False)
            self._native_failed = True
            self.statusBar().showMessage(message)
            return
        if self.controller:
            self.controller.pause()
            self.controller.error = message
        self.statusBar().showMessage(message)

    def submit(self, purpose, operation, *args):
        request = self.owner.clip_feature.external(operation, *args)
        self.pending[request] = purpose
        return request

    def consume(self, event):
        if self.source_files.consume(event) or self.thumbnails.consume(event) or self.analysis.consume(event):
            return True
        if event.get("kind") != "repository" or event.get("id") not in self.pending:
            return False
        purpose = self.pending.pop(event["id"])
        if "error" in event:
            self.statusBar().showMessage(tr("Не сохранено: {v0}").format(v0=event["error"]))
            dialog = self.owner._note_dialog
            if isinstance(purpose, tuple) and purpose[0] == "retime" and dialog and dialog.cut and dialog.cut["id"] == purpose[1]:
                dialog.cut_retimed(None, event["error"])
            if purpose in ("save", "state"):
                self._failed_save = True
                self.retry_save.show()
            self._closing = self._close_saved = False
            if self.analysis.closing and not self.analysis.busy:
                self.analysis.closing, self.analysis.close_started = False, None
            return True
        value = event["result"]
        if purpose == "list":
            self.queue = value["queue"]
            self.sessions.blockSignals(True)
            self.sessions.clear()
            for item in value["items"]:
                self.sessions.addItem(item["name"], item["id"])
            for item in value.get("legacy", []):
                self.sessions.addItem(tr("{v0} · фрагментов: {v1}").format(v0=item["name"], v1=item["clips"]), {"path": item["path"], "id": item["source_id"]})
            if self.project:
                self.sessions.setCurrentIndex(max(0, self.sessions.findData(self.project["id"])))
            self.sessions.blockSignals(False)
            if self._queued_paths:
                paths, self._queued_paths = self._queued_paths, []
                self.open_paths(paths)
            elif self.project is None and self.restore:
                self.restore = False
                if value["last"] and self.sessions.findData(value["last"]) >= 0:
                    self.load_project(value["last"])
                elif value.get("legacy"):
                    self.load_project(self.sessions.itemData(0 if not value["items"] else len(value["items"])))
        elif isinstance(purpose, tuple) and purpose[0] == "open":
            self.apply_project(value["project"])
            errors = [*purpose[1], *value["errors"]]
            self.statusBar().showMessage("\n".join(map(str, errors)) if errors else
                                         tr("Запись открыта: {v0}").format(v0=self.project["name"]))
            self.submit("list", "multicam_projects")
        elif isinstance(purpose, tuple) and purpose[0] == "advance":
            resume = self.owner._voice_epoch == purpose[1] and not self._closing
            self.apply_project(value)
            self.controller.seek(self.controller.timeline_bounds[0])
            if resume:
                self.controller.play()
        elif purpose in ("load", "save"):
            self.apply_project(value)
            self.submit("list", "multicam_projects")
            self._failed_save = False
            self._unsaved_project = None
            self.retry_save.hide()
        elif isinstance(purpose, tuple) and purpose[0] == "relocated":
            if not self._closing:
                if purpose[1]:
                    self.reader.read([value])
                else:
                    self.submit("load", "select_review_project", self.project["id"])
        elif isinstance(purpose, tuple) and purpose[0] == "legacy":
            if not self.legacy_source or self.legacy_source["id"] != purpose[1]:
                return True
            from freestyle_video_player.ui.clip_panel import clip_text
            self.cuts.clear()
            self.cut_values = {}
            for clip in value:
                item = QListWidgetItem(clip_text(dict(clip, thumbnail_error=not clip["thumbnail_path"]), None))
                self.keep_cut(item, {"id": clip["id"], "clip": clip})
                self.cuts.addItem(item)
                if clip["thumbnail_path"]:
                    self.owner.image_loader.load([clip["thumbnail_path"]], ("legacy_review", clip["id"]))
            self.statusBar().showMessage(tr("Исходник недоступен. Клипы и миниатюры сохранены; укажите файл через «Найти исходник»."))
        elif purpose == "state":
            self._failed_save = False
            self.retry_save.hide()
        elif isinstance(purpose, tuple) and purpose[0] == "cut":
            self.project["cuts"].insert(0, value)
            self.draft = None
            self.refresh_cuts()
            self.owner.clip_feature.refresh()
            cameras = recorded_cameras(value["spans"])
            self.statusBar().showMessage(tr("Парный фрагмент сохранён: два ракурса, одна заметка") if len(cameras) > 1
                                         else tr("Фрагмент сохранён только с камеры {v0}: другая камера в это время не записывала").format(v0=cameras[0] + 1)
                                         if len(value["spans"]) > 1 else tr("Фрагмент сохранён"))
            if self.auto_voice.isChecked() and self.controller.epoch == purpose[1] and not self._closing:
                self.record_note(value, purpose[2])
        elif purpose == "delete":
            self.project["cuts"] = value["cuts"]
            self.refresh_cuts()
            self.owner.clip_feature.refresh()
        elif isinstance(purpose, tuple) and purpose[0] == "retime":
            self.project["cuts"] = value["cuts"]
            self.refresh_cuts()
            self.owner.clip_feature.refresh()
            cut = next((item for item in value["cuts"] if item["id"] == purpose[1]), None)
            self.statusBar().showMessage(tr("Время фрагмента изменено"))
            dialog = self.owner._note_dialog
            if dialog and dialog.cut and dialog.cut["id"] == purpose[1]:
                dialog.cut_retimed(cut)
        if self._closing and not self.pending:
            QTimer.singleShot(0, self.close)
        return True

    def apply_project(self, project):
        self.restore_activity_speed()
        self.legacy_source = None
        self.source_files.load(project["id"])
        self.project = project
        self.thumbnails.errors.clear()
        self.draft = project.get("draft")
        self.secondary.blockSignals(True)
        self.secondary.setChecked(project.get('secondary_visible', True))
        self.secondary.blockSignals(False)
        self.activity_mode.blockSignals(True)
        self.activity_mode.setCurrentIndex(max(0, self.activity_mode.findData(project.get('activity_mode', 'normal'))))
        self.activity_mode.blockSignals(False)
        self.pip_size.blockSignals(True)
        self.pip_size.setValue(round(project["pip"]["width"] * 100))
        self.pip_size.blockSignals(False)
        self.stage.configure(project["primary"], project["pip"], self.isFullScreen(), self.secondary.isChecked())
        if self.controller:
            self.controller.set_project(project)
        self.analysis.load(project)
        self.refresh_cuts()
        self.sessions.setCurrentIndex(max(0, self.sessions.findData(project["id"])))
        dated = all(track.get("recorded_at") is not None for track in project["tracks"])
        self.sync_status.setText(tr("Сдвиг камеры 2: {v0}").format(v0=clock_text(project["offset"], True)) +
            ("" if dated else " · " + tr("Проверьте совмещение вручную")))
        self.update_camera_controls()

    def update_camera_controls(self):
        """Two-camera controls appear only once a second camera is added."""
        two = self.cameras == 2
        aligning = self.alignment_view.active
        for widget in (self.one_view, self.two_views, self.single_gpu, self.view_controls,
                       self.align_button, self.remove_camera_button):
            widget.setVisible(two and not self.isFullScreen() and not aligning if widget is self.view_controls else two)
        self.add_camera_button.setVisible(not two)
        self.add_camera_button.setEnabled(self.project is not None)
        self.files_button.setText(tr("Файлы камер…") if two else tr("Части записи…"))
        self.files_button.setEnabled(self.project is not None)
        self.analyze_button.setText(tr('Анализ основной камеры…') if two else tr('Анализ записи…'))
        self.voice_status.setText(tr("Общая заметка для обоих ракурсов") if two else tr("Голосовая заметка к выбранному фрагменту"))

    def busy(self):
        return bool(self.pending or self.reader.busy or self.owner.voice.busy or (self.controller and self.controller.aligning))

    def open_paths(self, paths):
        """Open each recording as its own one-camera session; show the first."""
        if not paths:
            return
        if self.busy():
            self.statusBar().showMessage(tr("Дождитесь завершения текущей операции"))
            return
        self.pause()
        self.save_state()
        try:
            self.reader.read(paths)
            self.statusBar().showMessage(tr("Читаем записи…"))
        except (RuntimeError, OSError) as error:
            self.statusBar().showMessage(str(error))

    def poll_reader(self):
        result = self.reader.poll()
        if result is None:
            return
        items, errors = result
        if items:
            self.submit(("open", tuple(errors)), "open_review_queue", items)
        elif errors:
            self.statusBar().showMessage("\n".join(map(str, errors)))

    def advance_queue_at_end(self):
        project_id = self.project["id"]
        if (self._queue_end != (project_id, self.controller.epoch, self.owner._voice_epoch)
                or self._closing or self.draft is not None or self.owner.voice.busy or self.reader.busy):
            self._queue_end = None
            return
        if self.pending:
            return
        self._queue_end = None
        if project_id in self.queue[:-1]:
            next_id = self.queue[self.queue.index(project_id) + 1]
            self.save_state()
            self.submit(("advance", self.owner._voice_epoch), "select_review_project", next_id)

    def adjacent_session(self, delta):
        index = self.sessions.currentIndex() + delta
        if 0 <= index < self.sessions.count() and not self.busy():
            self.sessions.setCurrentIndex(index)
            self.load_project(self.sessions.itemData(index))

    def load_project(self, project_id):
        if isinstance(project_id, dict):
            if Path(project_id["path"]).is_file():
                self.open_paths([project_id["path"]])
            elif self.project:
                self.source_files.choose(project_id)
            else:
                self.source_files.reset()
                self.legacy_source = project_id
                self.submit(("legacy", project_id["id"]), "legacy_review_clips", project_id["id"])
            return
        if project_id and not self.pending and not self.owner.voice.busy and not (self.controller and self.controller.aligning):
            continue_queue = (self.project and self.project["id"] in self.queue and project_id in self.queue
                              and self.controller and self.controller.playing)
            self.pause()
            self.save_state()
            purpose = ("advance", self.owner._voice_epoch) if continue_queue else "load"
            self.submit(purpose, "select_review_project", project_id)

    def choose_source(self):
        if not self._closing:
            self.source_files.choose(self.legacy_source)

    def legacy_image_loaded(self, tag, images, error):
        if not self.legacy_source or not tag or tag[0] != "legacy_review" or error:
            return
        for row in range(self.cuts.count()):
            item = self.cuts.item(row)
            if self.cut_of(item)["id"] == tag[1]:
                item.setIcon(QIcon(QPixmap.fromImage(images[0])))
                break

    def add_camera(self):
        if not self.project:
            self.statusBar().showMessage(tr("Сначала откройте запись первой камеры"))
        elif self.cameras == 1:
            self.files(False, add_camera=True)

    def remove_camera(self):
        if not self.project or self.cameras != 2 or self.busy():
            return
        answer = QMessageBox.question(self, tr("Убрать камеру 2"),
            tr("Убрать записи второй камеры из сессии? Уже сохранённые фрагменты и их экспорт не изменятся."))
        if answer != QMessageBox.StandardButton.Yes:
            return
        value = deepcopy(self.project)
        value.pop("cuts", None)
        value.update(tracks=value["tracks"][:1], primary=0, offset=[0, 1], secondary_visible=False)
        self.pause()
        self.save_project(validate_project(value))

    def busy_reason(self):
        if self.owner.voice.busy:
            return tr("Сначала остановите запись голосовой заметки")
        if self.controller and self.controller.aligning:
            return tr("Сначала закончите синхронизацию камер")
        if self.reader.busy:
            return tr("Дождитесь окончания чтения записей")
        if self.pending:
            return tr("Дождитесь завершения текущей операции")
        return ""

    def files(self, fresh=False, add_camera=False):
        if self.files_dialog:
            # It may be hidden behind the player window: bring it back.
            self.files_dialog.showNormal()
            self.files_dialog.raise_()
            self.files_dialog.activateWindow()
            return
        if self.busy():
            self.statusBar().showMessage(self.busy_reason() or tr("Дождитесь завершения текущей операции"))
            return
        self.pause()
        self.files_dialog = CameraFilesDialog(None if fresh else self.project, self, add_camera=add_camera)
        self.files_dialog.save_requested.connect(self.save_project)
        self.files_dialog.finished.connect(lambda result: setattr(self, "files_dialog", None))
        self.files_dialog.show()
        self.files_dialog.raise_()
        self.files_dialog.activateWindow()

    def save_project(self, value):
        self._unsaved_project = deepcopy(value)
        self.submit("save", "save_multicam_project", value)

    def retry_persistence(self):
        if self._unsaved_project:
            self.save_project(self._unsaved_project)
        else:
            self.save_state()

    def alignment(self):
        """«Совместить камеры»: both cameras side by side in this window, each with its own controls."""
        if (not self.project or self.cameras != 2 or not self.controller or self.alignment_view.active
                or self.files_dialog or self._closing):
            return
        if self.busy():
            self.statusBar().showMessage(self.busy_reason() or tr("Дождитесь завершения текущей операции"))
            return
        if self.isFullScreen():
            self.toggle_fullscreen()
        self.pause()
        self._alignment_view_state = (self.stage.primary, self.secondary.isChecked())
        self.controller.begin_alignment()
        self.stage.configure(self.stage.primary, self.stage.pip, False, secondary_visible=True)
        self.alignment_view.start(self.controller, self.stage.primary)
        self.refresh_chrome()

    def alignment_primary(self, camera):
        if self.alignment_view.active:
            self.stage.configure(camera, self.stage.pip)
            self.controller.primary(camera)

    def finish_alignment(self, apply):
        """Apply saves the new offset (only when the cameras moved apart) and the primary camera.

        Cancel, Esc and ✕ bring back the previous offset, position, primary camera and view.
        """
        if not self.alignment_view.active:
            return
        primary, secondary = self._alignment_view_state
        if apply:
            project = self.controller.align_current(self.alignment_view.primary())
            if project is None:
                self.statusBar().showMessage(tr("Дождитесь кадров обеих камер"))
                return
            primary = project["primary"]
        else:
            self.controller.cancel_alignment()
        self.alignment_view.stop()
        self._alignment_view_state = None
        self.stage.configure(primary, self.stage.pip, secondary_visible=secondary)
        self.controller.primary(primary)
        self.controller.show_secondary(secondary)
        self.refresh_chrome()
        if apply:
            self.save_project(project)
        focus_video_surface(self.stage.cards[self.stage.primary].surface)

    def save_state(self):
        if not self.project or not self.controller or self._closed or "state" in self.pending.values():
            return
        self.project.update(position=rational(seconds(self.controller.position)), draft=self.draft,
                            primary=self.stage.primary, pip=dict(self.stage.pip),
                            secondary_visible=self.secondary.isChecked(), activity_mode=self.activity_mode.currentData())
        if self._failed_save:
            self.save_project(self.project)
        else:
            self.submit("state", "save_multicam_state", self.project["id"], {key: self.project[key] for key in ("position", "draft", "primary", "pip", "secondary_visible", "activity_mode")})

    def refresh_cuts(self):
        selected = {self.cut_of(item)["id"] for item in self.cuts.selectedItems()}
        select_first = not self.cuts.count() or bool(selected)
        current = self.cuts.currentItem()
        current_id = self.cut_of(current)["id"] if current else None
        self.cuts.clear()
        self.cut_values = {}
        rows = {}
        for cut in self.project.get("cuts", []):
            note = cut["clip"].get("note") or {}
            fields = note.get("fields", {})
            text = f"{clock_text(cut['begin'], True)} → {clock_text(cut['end'], True)}"
            cameras = recorded_cameras(cut["spans"])
            if len(cameras) > 1:
                text += " · " + str(tr("Два ракурса"))
            elif len(cut["spans"]) > 1:
                text += " · " + str(tr("Только камера {v0}")).format(v0=cameras[0] + 1)
            if fields.get("athlete") or fields.get("trick"):
                text += " · " + " / ".join(value for value in (fields.get("athlete"), fields.get("trick")) if value)
            item = QListWidgetItem(text)
            self.keep_cut(item, cut)
            self.cuts.addItem(item)
            clip = cut["clip"]
            rows[(clip["id"], clip["current_revision"])] = (cut, item)
            if cut["id"] in selected:
                item.setSelected(True)
                if cut["id"] == current_id:
                    self.cuts.setCurrentItem(item, QItemSelectionModel.SelectionFlag.NoUpdate)
        self.thumbnails.update_rows(rows)
        if select_first and self.cuts.count() and not self.cuts.selectedItems():
            self.cuts.setCurrentRow(0, QItemSelectionModel.SelectionFlag.ClearAndSelect)

    def selected_cut(self):
        current = self.cuts.currentItem()
        if current and current.isSelected():
            return self.cut_of(current)
        items = self.cuts.selectedItems()
        item = items[0] if items else self.cuts.item(0) if self.cuts.count() == 1 else None
        return self.cut_of(item) if item else None

    def keep_cut(self, item, value):
        # Qt item data cannot hold every Python int (Windows file ids,
        # nanosecond times), so the list keeps only a key into this dict.
        key = str(len(self.cut_values))
        self.cut_values[key] = value
        item.setData(Qt.ItemDataRole.UserRole, key)

    def cut_of(self, item):
        return self.cut_values[item.data(Qt.ItemDataRole.UserRole)]

    def review_cut(self, item):
        if self.legacy_source:
            return
        cut = self.cut_of(item)
        self.pause()
        self.controller.set_project(cut["timeline"], seconds(cut["begin"]))
        self.controller.primary(self.stage.primary)
        self.controller.show_secondary(self.secondary.isChecked())
        self.statusBar().showMessage(tr("Просмотр сохранённого совмещения фрагмента"))

    def mark_in(self):
        if not self.can_mark():
            return
        self.restore_activity_speed()
        self.draft = rational(seconds(self.controller.position))
        self.save_state()

    def cancel_mark(self):
        self.draft = None
        self.save_state()

    def mark_toggle(self):
        self.mark_in() if self.draft is None else self.mark_out()

    def can_mark(self):
        return bool(self.project and self.controller and not self.controller.aligning and not self.pending
                    and not self._closing and not self.owner.voice.busy and not self.controller.error)

    def mark_out(self):
        if self.draft is not None:
            self.create_cut(self.draft, rational(seconds(self.controller.position)))

    def mark_retro(self):
        if self.can_mark():
            end = seconds(self.controller.position)
            self.create_cut(rational(max(seconds(bounds(self.controller.project)[0]), end - seconds(self.retro.value()))), rational(end))

    def create_cut(self, begin, end):
        if not self.can_mark():
            return
        try:
            cut_spans(self.controller.project, begin, end)
            playing = self.controller.playing
            if self.auto_voice.isChecked():
                self.pause()
            self.submit(("cut", self.controller.epoch, playing), "create_multicam_cut", self.project["id"], self.controller.project, begin, end)
        except (RuntimeError, OSError, ValueError) as error:
            self.statusBar().showMessage(str(error))

    def delete_selected(self):
        cut = self.selected_cut()
        if cut:
            self.delete_cut(cut["id"])

    def cut_for_clip(self, clip_id):
        if self.legacy_source:
            return None
        return next((cut for cut in (self.project or {}).get("cuts", []) if cut["clip"]["id"] == clip_id), None)

    def cut_position(self):
        return self.controller.position if self.controller else 0

    def delete_cut(self, cut_id):
        if not self.can_mark():
            self.statusBar().showMessage(tr("Сейчас фрагмент нельзя изменить: дождитесь окончания записи или сохранения"))
            return None
        return self.submit("delete", "delete_multicam_cut", cut_id, True)

    def retime_cut(self, cut_id, begin, end):
        if not self.can_mark():
            raise RuntimeError(tr("Сейчас фрагмент нельзя изменить: дождитесь окончания записи или сохранения"))
        return self.submit(("retime", cut_id), "retime_multicam_cut", cut_id, begin, end)

    def cuts_menu(self, point):
        item = self.cuts.itemAt(point)
        if item is None or self.legacy_source:
            return
        self.cuts.setCurrentItem(item)
        menu = QMenu(self)
        menu.addAction(tr("Заметка и время…"), self.open_note)
        menu.addAction(tr("Записать голосовую заметку"), self.record_selected)
        menu.addSeparator()
        menu.addAction(tr("Удалить фрагмент"), self.delete_selected)
        menu.exec(self.cuts.viewport().mapToGlobal(point))

    def undo(self):
        if not self.can_mark():
            return
        self.submit("delete", "undo_multicam_action", self.project["id"])

    def open_note(self):
        cut = self.selected_cut()
        if cut:
            self.pause()
            self.owner.open_note(cut["clip"], parent=self)
        else:
            self.statusBar().showMessage(tr('Выберите фрагмент для заметки'))

    def record_selected(self):
        cut = self.selected_cut()
        if cut and self.project and self.controller and not self.owner.voice.busy:
            self.record_note(cut, self.controller.playing)

    def record_note(self, cut, playing):
        self.pause()
        lease = {"generation": self.owner.controller.state.generation, "epoch": self.owner._voice_epoch,
                 "playing": playing, "multicam": self.identity, "multicam_epoch": self.controller.epoch}
        try:
            self.owner.begin_voice(cut["clip"]["id"], lease)
        except (RuntimeError, ValueError, OSError) as error:
            self.voice_status.setText(str(error))

    def consume_voice(self, event):
        if event["kind"] in ("voice_state", "voice_message", "voice_error"):
            self.voice_status.setText(event["message"])
        elif event["kind"] == "devices":
            self.microphone.apply_devices(event["devices"], self.owner.voice.config.get("device_id", ""))
        elif event["kind"] in ('note', 'note_saved') and self.project:
            for cut in self.project.get("cuts", []):
                if event["note"]["clip_id"] == cut["clip"]["id"]:
                    cut["clip"]["note"] = event["note"]
            self.refresh_cuts()

    def voice_resume(self, lease):
        if (self.controller and lease.get("multicam") == self.identity and lease.get("multicam_epoch") == self.controller.epoch
                and lease["playing"] and not self._closing):
            self.controller.play()

    def choose_microphone(self, index):
        value = self.microphone.itemData(index)
        combo = self.owner.device_combo
        selected = combo.findData(value)
        if selected < 0:
            combo.addItem(self.microphone.itemText(index), value)
            selected = combo.count() - 1
        combo.setCurrentIndex(selected)
        self.owner.save_voice_settings()

    def export(self, *, all_cuts=False):
        ids = ([cut['id'] for cut in (self.project or {}).get('cuts', [])] if all_cuts else
               [self.cut_of(item)["id"] for item in self.cuts.selectedItems()])
        if not self.project or not ids or self._closing or self.owner.voice.busy or self.owner.processing.export_busy:
            return
        folder = QFileDialog.getExistingDirectory(self, tr("Папка экспорта"), self.owner.processing.settings.get("export_root", ""))
        if folder:
            try:
                if all_cuts:
                    self.owner.processing.export_all_multicam(self.project['id'], folder)
                else:
                    self.owner.processing.export_multicam(ids, folder)
            except (RuntimeError, ValueError, OSError) as error:
                self.statusBar().showMessage(str(error))
            self.refresh_export_controls()

    def refresh_export_controls(self):
        processing = self.owner.processing
        available = not (self._closing or self.owner.voice.busy or self.owner._voice_pending or processing.export_busy)
        self.action_buttons["export"].setEnabled(available and bool(self.project and self.cuts.selectedItems()))
        self.action_buttons["export"].setText(tr("Экспорт идёт…") if processing.export_busy else tr("Экспортировать выбранные…"))
        all_enabled = available and bool(self.project and self.project.get("cuts"))
        self.export_all_button.setEnabled(all_enabled)
        self.export_all_view_button.setEnabled(all_enabled)
        if not self.isFullScreen():
            progress = processing.export_progress
            reason = tr("Идёт запись аудиозаметки") if self.owner.voice.busy or self.owner._voice_pending else tr("Распознаётся аудиозаметка")
            self.export_panel.apply(progress.snapshot() if progress else None, reason)

    def pause(self):
        self.restore_activity_speed()
        if self.controller:
            self.controller.pause()
        self.owner.user_transport_changed()

    def toggle_play(self):
        if not self.controller or not self.project or self.owner.voice.busy or self.controller.aligning:
            return
        self.owner.user_transport_changed()
        self.restore_activity_speed()
        if self.controller.playing:
            self.controller.pause()
        else:
            self.controller.play()

    def seek(self, at):
        if self.controller and not self.controller.aligning:
            self.restore_activity_speed()
            self.owner.user_transport_changed()
            self.controller.seek(at)

    def seek_delta(self, delta):
        if self.controller:
            self.seek(self.controller.position + delta)

    def step(self, delta):
        if not self.controller or not self.project or self.owner.voice.busy or self.controller.aligning:
            return
        self.restore_activity_speed()
        self.owner.user_transport_changed()
        if not self.controller.step(delta):
            self.statusBar().showMessage(tr("Дождитесь кадра основной камеры"))

    def scrub_start(self):
        if self.controller:
            self._scrub_playing = self.controller.playing
            self.pause()

    def scrub_end(self):
        self.seek(self.slider.value() / 1000)
        if self.controller and getattr(self, "_scrub_playing", False) and not self.owner.voice.busy:
            self.controller.play()

    def change_speed(self, value):
        if self.controller:
            self.restore_activity_speed()
            self.owner.user_transport_changed()
            self.controller.set_speed(value)

    def change_primary(self, camera):
        if self.project:
            self.restore_activity_speed()
            self.stage.configure(camera, self.stage.pip)
            self.controller.primary(camera)
            self.save_state()

    def change_secondary(self, visible):
        if self.controller and self.project:
            self.restore_activity_speed()
            self.controller.show_secondary(visible)
            self.stage.configure(self.stage.primary, self.stage.pip, secondary_visible=visible or self.controller.aligning)
            self.save_state()
        self.update_view_bar()

    def update_view_bar(self):
        visible = self.secondary.isChecked() or bool(self.controller and self.controller.aligning)
        self.one_view.setChecked(not visible)
        self.two_views.setChecked(visible)
        self.one_view.setEnabled(not bool(self.controller and self.controller.aligning))
        self.two_views.setEnabled(not bool(self.controller and self.controller.aligning))
        self.single_gpu.setEnabled(not self._closing and not self.owner.voice.busy)
        self.fullscreen_view_button.setText(tr('Вернуться в окно') if self.isFullScreen() else tr('Полный экран'))
        self.note_view_button.setEnabled(self.selected_cut() is not None and not self._closing)
        self.view_hint.setText(((tr('Вывод как в обычном плеере') if self._native_single else tr('Совместимый вывод'))
            + ' · ' + tr('Фрагменты сохраняются с обеих камер')) if self.cameras == 2 else '')

    def change_activity_mode(self):
        self.restore_activity_speed()
        self.save_state()

    def restore_activity_speed(self):
        if self._auto_fast:
            self._auto_fast = False
            if self.controller:
                self.controller.set_speed(self.speed.currentData())

    def edit_camera_analysis(self):
        if not self.project or not self.controller or self.controller.aligning or self._closing:
            return
        if self.analysis_dialog:
            self.analysis_dialog.raise_()
            return
        if self.analysis.busy or self.owner.voice.busy or self.owner.processing.active or self.owner.processing.queue or self.owner.processing.export_busy:
            self.statusBar().showMessage(tr('Завершите или отмените текущую обработку'))
            return
        self.pause()
        camera = self.stage.primary
        at = self.controller.position
        upper = float(bounds(self.project)[1])
        location = locate(self.project, camera, min(at, upper - 1e-6))
        index = location[0] if location else 0
        config = self.analysis.configs[camera][index]
        position = max(0., at - (float(seconds(self.project['offset'])) if camera else 0.))
        dialog = self.analysis_dialog = AnalysisDialog(config, position, self)
        dialog.setWindowTitle(tr('Анализ камеры {v0} — все части').format(v0=camera + 1))
        if location:
            part = self.project["tracks"][camera]["parts"][index]
            try:
                dialog.preview_part(part, rational(seconds(part["origin"]) + seconds(location[1])),
                                    self.owner.clip_feature.root / "cache", self.owner.image_loader)
            except (OSError, RuntimeError) as error:
                dialog.status.setText(str(error))
        else:
            dialog.status.setText(tr("На этом месте у камеры нет записи"))
        dialog.accepted.connect(lambda: self.start_camera_analysis(camera, dialog))
        dialog.finished.connect(lambda result: setattr(self, 'analysis_dialog', None))
        dialog.open()

    def start_camera_analysis(self, camera, dialog):
        try:
            self.analysis.analyze(camera, dialog.values(), dialog.start.currentData(), self.owner.processing.settings.get('model_path'))
        except (RuntimeError, ValueError, OSError) as error:
            self.statusBar().showMessage(str(error))

    def apply_activity(self):
        mode = self.activity_mode.currentData()
        reason = tr('Обычный просмотр')
        controller = self.controller
        suspended = (not controller or not self.project or self._closing or controller.aligning or self.analysis_dialog
            or self.files_dialog or self.draft is not None or self.owner.voice.busy or self.pending
            or self.slider.isSliderDown())
        if mode != 'normal' and not suspended:
            ready = controller.playing and not controller.waiting and not any(controller._needs_seek[c] for c in controller.preview_cameras)
            if self.stage.primary in self.analysis.invalid:
                self.restore_activity_speed()
                reason = tr('Исходник изменился')
            elif ready:
                same_track = (self.analysis.project and self.analysis.project['tracks'][self.stage.primary]
                              == controller.project['tracks'][self.stage.primary])
                kind, target = activity_navigation(controller.project, self.stage.primary,
                    self.analysis.runs[self.stage.primary] if same_track else [], controller.position)
                reason = {'gap': tr('На этом месте у камеры нет записи'), 'missing': tr('Нет результатов анализа'),
                    'uncovered': tr('Этот участок ещё не проверен'), 'unknown': tr('Недостоверные кадры — просмотр без пропуска'),
                    'active': tr('Обнаружена активность'), 'empty': tr('Пустой участок')}[kind]
                if kind == 'empty' and mode == 'speed':
                    if not self._auto_fast:
                        controller.set_speed(8.)
                        self._auto_fast = True
                    reason = tr('Пустой участок · 8×')
                else:
                    self.restore_activity_speed()
                if kind == 'empty' and mode == 'skip' and target is not None:
                    controller.seek(target)
                    reason = tr('Переход к ') + clock_text(target, True)
            else:
                self.restore_activity_speed()
                reason = tr('На паузе — включите воспроизведение') if not controller.playing else tr('Переход по видео…')
        else:
            self.restore_activity_speed()
            if mode != 'normal':
                reason = tr('Пауза автопропуска: завершите фрагмент') if self.draft is not None else tr('Пауза после ручного управления')
        self.activity_status.setText(reason)

    def change_corner(self, index):
        x, y = self.corner.itemData(index)
        self.stage.pip.update(x=x, y=y)
        self.stage.layout_cards()
        self.save_state()

    def resize_pip(self, value):
        self.stage.pip["width"] = value / 100
        self.stage.layout_cards()

    def pip_changed(self, value):
        self.pip_size.blockSignals(True)
        self.pip_size.setValue(round(value["width"] * 100))
        self.pip_size.blockSignals(False)
        self.save_state()

    def double_click(self, origin):
        now = time.monotonic()
        if self._last_click and self._last_click[1] != origin and now - self._last_click[0] < .25:
            return
        self._last_click = (now, origin)
        self.toggle_fullscreen()

    def toggle_fullscreen(self):
        self.owner.toggle_fullscreen()

    def refresh_chrome(self):
        """Show the review controls that fit the window state; none while aligning cameras."""
        fullscreen, aligning = self.isFullScreen(), self.alignment_view.active
        for widget in self.chrome:
            widget.setVisible(not fullscreen and not aligning
                              and (widget is not self.export_panel or self.export_panel._last is not None))
        self.view_bar.setVisible(not aligning)
        self.layout().setContentsMargins(*(0, 0, 0, 0) if fullscreen or aligning else (9, 9, 9, 9))
        self.update_camera_controls()

    def window_state_changed(self):
        if not hasattr(self, "chrome") or self._closed:
            return
        fullscreen = self.isFullScreen()
        self.refresh_chrome()
        self.stage.configure(self.stage.primary, self.stage.pip, fullscreen)
        focus_video_surface(self.stage.cards[self.stage.primary].surface)
        self.update_view_bar()

    def tick(self):
        if self._closed or self._switching_output:
            return
        self.source_files.poll()
        self.relink_button.setVisible(bool(self.legacy_source or any(not s["available"] for s in self.source_files.sources)))
        self.thumbnails.poll(self._closing or self.owner.voice.busy or self.owner.processing.export_busy)
        self.poll_reader()
        if self.controller and self.project:
            try:
                self.sync_output_mode()
                visible = self.secondary.isChecked() or self.controller.aligning
                if self.stage.secondary_visible != visible:
                    self.stage.configure(self.stage.primary, self.stage.pip, secondary_visible=visible)
                # Map the native/GL surfaces before asking mpv to initialize a
                # video output. A hidden OpenGL widget cannot initialize its
                # renderer, and readiness would otherwise wait on visibility.
                upper = self.controller.timeline_bounds[1]
                sample = min(self.controller.position, upper - 1e-6)
                for camera, card in enumerate(self.stage.cards):
                    target = (self.controller._preview[camera] if self.controller.aligning else
                              self.controller.location(camera, sample))
                    card.display(target is not None, tr("На этом месте у камеры нет записи"))
                was_playing = self.controller.playing
                for camera, event in self.controller.tick():
                    if event.kind == 'video_focus' and event.generation == self.controller.controllers[camera].state.generation:
                        if self.isActiveWindow() and QApplication.activeModalWidget() is None:
                            focus_video_surface(self.stage.cards[camera].surface)
                    elif event.kind == "video_double_click" and event.generation == self.controller.controllers[camera].state.generation:
                        self.double_click("mpv")
                    elif event.kind == "command_error" and event.value.get("kind") == "recording_status":
                        if self.isFullScreen():
                            self.toggle_fullscreen()
                        self.statusBar().showMessage(event.value["message"])
                at = self.controller.position
                lower, upper = self.controller.timeline_bounds
                if was_playing and not self.controller.playing and at >= upper and not self.controller.error:
                    self._queue_end = (self.project["id"], self.controller.epoch, self.owner._voice_epoch)
                if self._queue_end:
                    self.advance_queue_at_end()
                update_panel = time.monotonic() - self._last_panel_update >= .1
                if update_panel:
                    self._last_panel_update = time.monotonic()
                    self.time.setText(f"{clock_text(at, True)} / {clock_text(upper)}")
                if update_panel and not self.slider.isSliderDown():
                    self.slider.setRange(round(float(lower) * 1000), round(float(upper) * 1000))
                    self.slider.setValue(round(at * 1000))
                for camera, card in enumerate(self.stage.cards):
                    index = self.controller.indices[camera]
                    text = tr("Камера {v0}").format(v0=camera + 1)
                    if index is not None:
                        part = self.controller.project["tracks"][camera]["parts"][index]
                        text += f" · {index + 1}/{len(self.controller.project['tracks'][camera]['parts'])} · {Path(part['path']).name}"
                    if card.title.text() != text:
                        card.title.setText(text)
                    card.display(self.controller.present[camera],
                        tr("Ожидаем видеодвижок") if self.controller.present[camera] else tr("На этом месте у камеры нет записи"))
                if self.controller.error:
                    if self._native_single:
                        self.backend_error(self.controller.error)
                    else:
                        self.statusBar().showMessage(self.controller.error)
                self.recording_osd()
                if self.alignment_view.active:
                    self.alignment_view.refresh()
            except (RuntimeError, ValueError, OSError) as error:
                self.backend_error(str(error))
        self.in_label.setText(tr("Начало: {v0}").format(v0=clock_text(self.draft, True)) if self.draft is not None else tr("IN не задан"))
        self.in_button.setEnabled(self.can_mark())
        for button in self.transport_buttons.values():
            button.setEnabled(bool(self.project and self.controller))
        self.out_button.setEnabled(self.can_mark() and self.draft is not None)
        self.microphone.setEnabled(not self.owner.voice.busy)
        self.update_view_bar()
        self.refresh_export_controls()
        self.analysis.poll(bool(self.owner.voice.busy or self.owner.voice.job or self.owner.processing.export_busy))
        self.apply_activity()
        if time.monotonic() - self._last_activity_update >= .1:
            self._last_activity_update = time.monotonic()
            self.analyze_button.setEnabled(bool(self.project and not self.analysis.busy and not self._closing))
            self.cancel_analysis.setEnabled(self.analysis.busy and not self._closing)
            camera = self.stage.primary
            runs = self.analysis.runs[camera]
            checked = sum(max(0., min(float(seconds(part['duration'])), run['covered_until']) - run['start'])
                          for part, run in zip(self.project['tracks'][camera]['parts'] if self.project else [], runs) if run)
            self.analysis_status.setText(self.analysis.message or tr('Камера {v0}: обработано {v1} · частей {v2}/{v3}').format(
                v0=camera + 1, v1=clock_text(checked), v2=sum(bool(run and run['state'] == 'complete') for run in runs), v3=len(runs)))
        if self.project and time.monotonic() - self._last_checkpoint > 5 and not self._closing and not self.pending:
            self._last_checkpoint = time.monotonic()
            self.save_state()
        if self._closing and not self.pending and not self.owner.voice.busy and not self._failed_save:
            self.close()

    def recording_osd(self):
        lines = []
        if self.draft is not None:
            lines.append(str(tr("● Идёт запись фрагмента")))
        if self.owner.voice.busy:
            lines.append(str(tr("● Идёт запись аудио")) if self.owner.voice.state == "recording" else str(tr("Подготовка / сохранение аудио…")))
        for camera, controller in enumerate(self.controller.controllers):
            text = "\n".join(lines) if self.isFullScreen() and camera == self.stage.primary else ""
            state = (controller.state.generation, text)
            if self._osd.get(camera) != state:
                controller.port.set_recording_status(text, controller.state.generation)
                self._osd[camera] = state

    def closeEvent(self, event):
        if self._closed:
            event.accept()
            return
        if self.owner.voice.busy:
            self.owner.voice.stop("close")
        if self.alignment_view.active:
            self.finish_alignment(False)
        if not self._closing:
            self.pause()
            self._closing = True
            self._close_saved = False
        if self.analysis_dialog:
            self.analysis_dialog.reject()
        if not self.analysis.shutdown():
            event.ignore()
            return
        if self.pending or self.owner.voice.busy:
            event.ignore()
            return
        if not self._close_saved:
            self.save_state()
            self._close_saved = True
        if self.pending or self.owner.voice.busy or self._failed_save:
            event.ignore()
            return
        if self.files_dialog:
            self.files_dialog.reject()
        self._closed = True
        QApplication.instance().removeEventFilter(self)
        self.timer.stop()
        self.reader.close()
        self.source_files.close()
        self.thumbnails.close()
        self.analysis.close()
        for port in self.ports:
            port.close()
        self.owner.review_closed(self)
        if self._close_parent:
            QTimer.singleShot(0, self.owner.close)
        event.accept()
