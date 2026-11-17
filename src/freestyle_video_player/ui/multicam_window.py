"""Synchronized camera review sharing the app's library, notes and export queue."""

from copy import deepcopy
from pathlib import Path
import time
from uuid import uuid4

from PySide6 import QtWidgets as NativeWidgets
from PySide6.QtCore import QEvent, QItemSelectionModel, QPoint, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QAbstractItemView, QAbstractSpinBox, QFileDialog,
    QHBoxLayout, QListWidget, QListWidgetItem, QSlider, QVBoxLayout)

from freestyle_video_player.application.i18n import tr
from freestyle_video_player.application.multicam import MulticamController
from freestyle_video_player.application.multicam_analysis import MulticamAnalysis
from freestyle_video_player.application.player import Phase, PlayerController
from freestyle_video_player.domain.clips import rational
from freestyle_video_player.domain.multicam import activity_navigation, bounds, clock_text, cut_spans, seconds
from freestyle_video_player.ui.export_status import ExportStatusPanel
from freestyle_video_player.ui.localized_widgets import (QCheckBox, QComboBox, QDoubleSpinBox,
    QLabel, QLineEdit, QMainWindow, QPushButton, QStatusBar, QWidget, bind_menu_bar)
from freestyle_video_player.ui.multicam_dialogs import CameraAlignmentDialog, CameraFilesDialog
from freestyle_video_player.ui.multicam_stage import MulticamStage
from freestyle_video_player.ui.processing_window import AnalysisDialog
from freestyle_video_player.ui.voice_window import MicrophoneComboBox
from freestyle_video_player.ui.video_surface import focus_video_surface


class MulticamWindow(QMainWindow):
    def __init__(self, owner):
        super().__init__(owner, Qt.WindowType.Window)
        self.owner = owner
        self.bindings = owner.bindings
        self.identity = uuid4().hex
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(tr("Две камеры — Freestyle Video Player"))
        self.resize(1240, 860)
        self.setMinimumSize(850, 620)
        self.setStyleSheet(owner.styleSheet())
        bind_menu_bar(self)
        self.setStatusBar(QStatusBar(self))
        self.project, self.controller = None, None
        self.ports, self.pending, self.shortcuts = [], {}, []
        self.files_dialog = self.alignment_dialog = None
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
        self._undo_deleted = None
        self._native_single = False
        self._native_camera = None
        self._switching_output = False
        self._output_error = ''
        self._build()
        QApplication.instance().installEventFilter(self)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(20)
        QTimer.singleShot(0, self.attach_backends)
        self.submit("list", "multicam_projects")

    def _build(self):
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        self.header = QWidget()
        row = QHBoxLayout(self.header)
        row.setContentsMargins(0, 0, 0, 0)
        self.sessions = QComboBox()
        self.sessions.setMinimumWidth(160)
        self.sessions.activated.connect(lambda index: self.load_project(self.sessions.itemData(index)))
        row.addWidget(self.sessions, 1)
        for title, action in ((tr("Новая сессия…"), lambda: self.files(True)),
                              (tr("Файлы камер…"), lambda: self.files(False)),
                              (tr("Совместить камеры…"), self.alignment)):
            button = QPushButton(title)
            button.clicked.connect(action)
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
        self.stage = MulticamStage()
        self.stage.double_clicked.connect(lambda: self.double_click("qt"))
        self.stage.pip_changed.connect(self.pip_changed)
        layout.addWidget(self.stage, 1)
        self.transport = QWidget()
        row = QHBoxLayout(self.transport)
        row.setContentsMargins(0, 0, 0, 0)
        for title, action in (("−3", lambda: self.seek_delta(-3)), (tr("Воспроизведение / пауза"), self.toggle_play),
                              ("+3", lambda: self.seek_delta(3))):
            button = QPushButton(title)
            button.clicked.connect(action)
            row.addWidget(button)
        self.time = QLabel("00:00:00 / 00:00:00")
        row.addWidget(self.time)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setAccessibleName(tr("Общая шкала двух камер"))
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
        row.addWidget(QLabel(tr("Основная камера и звук")))
        self.primary = QComboBox()
        for camera in range(2):
            self.primary.addItem(tr("Камера {v0}").format(v0=camera + 1), camera)
        self.primary.activated.connect(self.change_primary)
        row.addWidget(self.primary)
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
        self.analyze_button = QPushButton(tr('Анализ основной камеры…'))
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
        retro = QPushButton(tr("Сохранить последние"))
        retro.clicked.connect(self.mark_retro)
        row.addWidget(retro)
        self.auto_voice = QCheckBox(tr("Голос после клипа"))
        self.auto_voice.setChecked(self.owner.auto_voice.isChecked())
        self.auto_voice.toggled.connect(self.owner.auto_voice.setChecked)
        self.owner.auto_voice.toggled.connect(self.auto_voice.setChecked)
        row.addWidget(self.auto_voice)
        layout.addWidget(self.clip_controls)
        self.cuts = QListWidget()
        self.cuts.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.cuts.setMaximumHeight(130)
        self.cuts.itemDoubleClicked.connect(self.review_cut)
        layout.addWidget(self.cuts)
        self.actions = QWidget()
        row = QHBoxLayout(self.actions)
        row.setContentsMargins(0, 0, 0, 0)
        for label, callback in ((tr("Заметка…"), self.open_note), (tr("Записать голосовую заметку"), self.record_selected),
                                (tr("Удалить фрагмент"), self.delete_selected), (tr("Отменить последнее"), self.undo),
                                (tr("Экспортировать выбранные…"), self.export)):
            button = QPushButton(label)
            button.clicked.connect(callback)
            row.addWidget(button)
        self.export_all_button = QPushButton(tr('Экспортировать всё…'))
        self.export_all_button.setToolTip(tr('Все фрагменты текущей сессии с обеих камер'))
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
        self.voice_status = QLabel(tr("Общая заметка для обоих ракурсов"))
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
            "fullscreen": self.toggle_fullscreen, "leave_fullscreen": lambda: self.toggle_fullscreen() if self.isFullScreen() else None,
            "mark_in": self.mark_in, "mark_out": self.mark_out, "mark_toggle": self.mark_toggle,
            "retro": self.mark_retro, "cancel_mark": self.cancel_mark, "undo": self.undo,
            'retro_10': lambda: self.retro.setValue(10), 'retro_20': lambda: self.retro.setValue(20),
            'retro_30': lambda: self.retro.setValue(30), 'toggle_secondary': self.secondary.toggle,
            'open': self.files,
            "voice_stop": lambda: self.owner.voice.stop(), "voice_cancel": lambda: self.owner.voice.stop("cancel"),
            "voice_record": self.record_selected}
        self._shortcut_keys = {}
        for action, callback in self._shortcut_callbacks.items():
            key = self.bindings.get(action)
            if not key:
                continue
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setAutoRepeat(action in ('back', 'forward'))
            shortcut.activated.connect(lambda function=callback, name=action: self.shortcut(name, function))
            self.shortcuts.append(shortcut)
            self._shortcut_keys[QKeySequence(key).toString(QKeySequence.SequenceFormat.PortableText)] = action
        key = self.bindings.get('toggle_secondary', '')
        self.secondary.setToolTip(tr('Второй ракурс: {v0}. Фрагменты сохраняются с обеих камер.').format(v0=key or '—'))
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
        if (not self._closed and event.type() in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress)
                and isinstance(watched, NativeWidgets.QWidget) and watched.window() is self):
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
                if not event.isAutoRepeat() or action in ('back', 'forward'):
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
        native = self.single_gpu.isChecked() and not self.secondary.isChecked() and not self.controller.aligning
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
        if self.analysis.consume(event):
            return True
        if event.get("kind") != "repository" or event.get("id") not in self.pending:
            return False
        purpose = self.pending.pop(event["id"])
        if "error" in event:
            self.statusBar().showMessage(tr("Не сохранено: {v0}").format(v0=event["error"]))
            if purpose in ("save", "state"):
                self._failed_save = True
                self.retry_save.show()
            self._closing = self._close_saved = False
            if self.analysis.closing and not self.analysis.busy:
                self.analysis.closing, self.analysis.close_started = False, None
            return True
        value = event["result"]
        if purpose == "list":
            self.sessions.blockSignals(True)
            self.sessions.clear()
            for item in value["items"]:
                self.sessions.addItem(item["name"], item["id"])
            self.sessions.blockSignals(False)
            if self.project is None and value["last"]:
                self.load_project(value["last"])
        elif purpose in ("load", "save"):
            self.apply_project(value)
            self.submit("list", "multicam_projects")
            self._failed_save = False
            self._unsaved_project = None
            self.retry_save.hide()
        elif purpose == "state":
            self._failed_save = False
            self.retry_save.hide()
        elif isinstance(purpose, tuple) and purpose[0] == "cut":
            self.project["cuts"].insert(0, value)
            self.draft = None
            self.refresh_cuts()
            self.owner.clip_feature.refresh()
            self.statusBar().showMessage(tr("Парный фрагмент сохранён: два ракурса, одна заметка"))
            if self.auto_voice.isChecked() and self.controller.epoch == purpose[1] and not self._closing:
                self.record_note(value, purpose[2])
        elif purpose == "delete":
            self.project["cuts"] = value["cuts"]
            self.refresh_cuts()
            self.owner.clip_feature.refresh()
        if self._closing and not self.pending:
            QTimer.singleShot(0, self.close)
        return True

    def apply_project(self, project):
        self.restore_activity_speed()
        self.project = project
        self.draft = project.get("draft")
        self.primary.setCurrentIndex(project.get("primary", 0))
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

    def load_project(self, project_id):
        if project_id and not self.pending and not self.owner.voice.busy and not (self.controller and self.controller.aligning):
            self.pause()
            self.save_state()
            self.submit("load", "multicam_project", project_id)

    def files(self, fresh=False):
        if self.files_dialog or self.pending or self.owner.voice.busy or (self.controller and self.controller.aligning):
            return
        self.pause()
        self.files_dialog = CameraFilesDialog(None if fresh else self.project, self)
        self.files_dialog.save_requested.connect(self.save_project)
        self.files_dialog.finished.connect(lambda result: setattr(self, "files_dialog", None))
        self.files_dialog.show()

    def save_project(self, value):
        self._unsaved_project = deepcopy(value)
        self.submit("save", "save_multicam_project", value)

    def retry_persistence(self):
        if self._unsaved_project:
            self.save_project(self._unsaved_project)
        else:
            self.save_state()

    def alignment(self):
        if not self.project or not self.controller or self.pending or self.owner.voice.busy or self.alignment_dialog:
            return
        self.pause()
        self.stage.configure(self.stage.primary, self.stage.pip, secondary_visible=True)
        self.alignment_dialog = CameraAlignmentDialog(self.controller, self)
        self.alignment_dialog.aligned.connect(self.save_project)
        self.alignment_dialog.finished.connect(self.alignment_finished)
        self.alignment_dialog.show()
        # Leave the camera images visible while operating the two timelines.
        area = self.screen().availableGeometry()
        dialog = self.alignment_dialog
        point = self.stage.mapToGlobal(QPoint(0, self.stage.height() + 4))
        dialog.move(max(area.left(), min(point.x(), area.right() - dialog.width() + 1)),
                    max(area.top(), min(point.y(), area.bottom() - dialog.height() + 1)))

    def alignment_finished(self, result):
        self.alignment_dialog = None
        # Cancelling restores timing; view choices made while aligning remain.
        self.controller.primary(self.stage.primary)
        self.controller.show_secondary(self.secondary.isChecked())
        self.stage.configure(self.stage.primary, self.stage.pip, secondary_visible=self.secondary.isChecked())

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
        selected = {item.data(Qt.ItemDataRole.UserRole)["id"] for item in self.cuts.selectedItems()}
        self.cuts.clear()
        for cut in self.project.get("cuts", []):
            note = cut["clip"].get("note") or {}
            fields = note.get("fields", {})
            text = f"{clock_text(cut['begin'], True)} → {clock_text(cut['end'], True)} · " + str(tr("Два ракурса"))
            if fields.get("athlete") or fields.get("trick"):
                text += " · " + " / ".join(value for value in (fields.get("athlete"), fields.get("trick")) if value)
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, cut)
            self.cuts.addItem(item)
            if cut["id"] in selected:
                item.setSelected(True)
        if self.cuts.count() and not self.cuts.selectedItems():
            self.cuts.setCurrentRow(0, QItemSelectionModel.SelectionFlag.ClearAndSelect)

    def selected_cut(self):
        items = self.cuts.selectedItems()
        item = items[0] if items else self.cuts.item(0) if self.cuts.count() == 1 else None
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def review_cut(self, item):
        cut = item.data(Qt.ItemDataRole.UserRole)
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
        if cut and self.can_mark():
            self._undo_deleted = cut["id"]
            self.submit("delete", "delete_multicam_cut", cut["id"], True)

    def undo(self):
        if not self.can_mark():
            return
        if self._undo_deleted:
            cut_id, self._undo_deleted = self._undo_deleted, None
            self.submit("delete", "delete_multicam_cut", cut_id, False)
        elif self.project.get("cuts"):
            self._undo_deleted = self.project["cuts"][0]["id"]
            self.submit("delete", "delete_multicam_cut", self._undo_deleted, True)

    def open_note(self):
        cut = self.selected_cut()
        if cut:
            self.pause()
            self.owner.open_note(cut["clip"], parent=self)
        else:
            self.statusBar().showMessage(tr('Выберите фрагмент для заметки'))

    def record_selected(self):
        cut = self.selected_cut()
        if cut and self.controller and not self.owner.voice.busy:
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
               [item.data(Qt.ItemDataRole.UserRole)["id"] for item in self.cuts.selectedItems()])
        if not ids or self.owner.voice.busy:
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
        self.export_all_view_button.setEnabled(bool(self.project and self.project.get('cuts')) and not self._closing
            and not self.owner.voice.busy and not self.owner.processing.export_busy)
        self.view_hint.setText((tr('Вывод как в обычном плеере') if self._native_single else tr('Совместимый вывод'))
            + ' · ' + tr('Фрагменты сохраняются с обеих камер'))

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
        index = self.controller.indices[camera] or 0
        config = self.analysis.configs[camera][index]
        position = max(0., self.controller.position - (float(seconds(self.controller.project['offset'])) if camera else 0.))
        dialog = self.analysis_dialog = AnalysisDialog(config, position, self)
        dialog.setWindowTitle(tr('Анализ камеры {v0} — все части').format(v0=camera + 1))
        surface = self.stage.cards[camera].surface
        dialog.canvas.image = surface.grabFramebuffer() if hasattr(surface, 'grabFramebuffer') else surface.grab().toImage()
        dialog.accepted.connect(lambda: self.start_camera_analysis(camera, dialog))
        dialog.finished.connect(lambda result: setattr(self, 'analysis_dialog', None))
        dialog.show()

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
        if self.isFullScreen():
            self.showMaximized() if getattr(self, "_was_maximized", False) else self.showNormal()
        else:
            self._was_maximized = self.isMaximized()
            self.showFullScreen()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, "chrome"):
            fullscreen = self.isFullScreen()
            for widget in self.chrome:
                widget.setVisible(not fullscreen and (widget is not self.export_panel or self.export_panel._last is not None))
            self.statusBar().setVisible(not fullscreen)
            self.centralWidget().layout().setContentsMargins(*(0, 0, 0, 0) if fullscreen else (9, 9, 9, 9))
            self.stage.configure(self.stage.primary, self.stage.pip, fullscreen)
            focus_video_surface(self.stage.cards[self.stage.primary].surface)
            self.update_view_bar()

    def tick(self):
        if self._closed or self._switching_output:
            return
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
            except (RuntimeError, ValueError, OSError) as error:
                self.backend_error(str(error))
        self.in_label.setText(tr("Начало: {v0}").format(v0=clock_text(self.draft, True)) if self.draft is not None else tr("IN не задан"))
        self.in_button.setEnabled(self.can_mark())
        self.out_button.setEnabled(self.can_mark() and self.draft is not None)
        self.microphone.setEnabled(not self.owner.voice.busy)
        self.update_view_bar()
        self.export_all_button.setEnabled(bool(self.project and self.project.get('cuts'))
            and not self._closing and not self.owner.voice.busy and not self.owner.processing.export_busy)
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
        progress = self.owner.processing.export_progress
        if not self.isFullScreen():
            self.export_panel.apply(progress.snapshot() if progress else None)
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
        for dialog in (self.files_dialog, self.alignment_dialog):
            if dialog:
                dialog.reject()
        self._closed = True
        QApplication.instance().removeEventFilter(self)
        self.timer.stop()
        self.analysis.close()
        for port in self.ports:
            port.close()
        self.owner._multicam_window = None
        if self._close_parent:
            QTimer.singleShot(0, self.owner.close)
        event.accept()
