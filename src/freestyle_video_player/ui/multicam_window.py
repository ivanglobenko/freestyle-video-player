"""Review of one recording or two synchronized cameras inside the main window.

A single recording is a session with one camera; a second camera is added to
the same session in place. Library, notes, voice and the export queue belong to
the main window (``owner``).
"""

from copy import deepcopy
from pathlib import Path
import sys
import time
from uuid import uuid4

from PySide6 import QtWidgets as NativeWidgets
from PySide6.QtCore import QEvent, QItemSelectionModel, QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QIcon, QPixmap, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QAbstractItemView, QFileDialog, QHBoxLayout, QInputDialog,
    QListWidget, QListWidgetItem, QMenu, QMessageBox, QSizePolicy, QToolButton, QVBoxLayout)

from freestyle_video_player.application.i18n import tr
from freestyle_video_player.application.multicam import MulticamController
from freestyle_video_player.application.multicam_analysis import MulticamAnalysis
from freestyle_video_player.application.models import usable_model
from freestyle_video_player.application.player import Phase, PlayerController
from freestyle_video_player.domain.clips import rational
from freestyle_video_player.application.worker_service import WorkerService
from freestyle_video_player.domain.multicam import (activity_navigation, bounds, clock_text, cut_spans, locate, recorded_cameras,
                                                    seconds, validate_project)
from freestyle_video_player.ui.export_status import AutoskipStatusPanel, ExportStatusPanel, StatusLinePanel
from freestyle_video_player.ui import theme
from freestyle_video_player.ui.localized_widgets import (QCheckBox, QComboBox, QDoubleSpinBox,
    QLabel, QPushButton, QWidget, remember)
from freestyle_video_player.ui.alignment_view import AlignmentView
from freestyle_video_player.ui.multicam_dialogs import CameraFilesDialog
from freestyle_video_player.ui.multicam_stage import MulticamStage
from freestyle_video_player.ui.processing_window import AnalysisDialog
from freestyle_video_player.ui.voice_window import MicrophoneComboBox
from freestyle_video_player.ui.fullscreen_overlay import ClipCard, FullscreenBar
from freestyle_video_player.ui.note_panel import NotePanel
from freestyle_video_player.ui.review_sources import ReviewSources
from freestyle_video_player.ui.review_widgets import (CARD_ROLE, ActionButton, ResponsiveRow, TimelineSlider, icon,
                                                      setup_card_strip)
from freestyle_video_player.ui.review_thumbnails import ReviewThumbnails
from freestyle_video_player.ui.video_surface import focus_video_surface
from freestyle_video_player.workers.multicam import multicam_probe_main
from freestyle_video_player.workers.playlist import recording_order


def panel(parent, margins, name="panel", vertical=False):
    """A styled background band with its own layout."""
    widget = QWidget(parent)
    widget.setObjectName(name)
    widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
    widget.setStyleSheet(f"QWidget#{name} {{ background: {theme.PANEL}; }}")
    layout = (QVBoxLayout if vertical else QHBoxLayout)(widget)
    layout.setContentsMargins(*margins)
    layout.setSpacing(8)
    return widget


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
        self.cuts.itemSelectionChanged.connect(self.update_markers)
        self.cuts.itemSelectionChanged.connect(self.sync_note_panel)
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
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        # 2. Files and views. Two-camera buttons appear only with a second camera.
        self.header = panel(self, (16, 8, 16, 8))
        self.view_bar = self.header  # The bar holds the view switch as well.
        self.header_row = ResponsiveRow()
        self.header.layout().addWidget(self.header_row)
        self.files_button = ActionButton(tr("Выбрать файлы…"), "files")
        self.files_button.clicked.connect(self.choose_files)
        self.one_view = ActionButton(tr("Один ракурс"), "one")
        self.two_views = ActionButton(tr("Два ракурса"), "two")
        segment = QWidget()
        segment_row = QHBoxLayout(segment)
        segment_row.setContentsMargins(0, 0, 0, 0)
        segment_row.setSpacing(0)
        for button, side in ((self.one_view, "left"), (self.two_views, "right")):
            button.setCheckable(True)
            button.setProperty("segment", side)
            segment_row.addWidget(button)
        self.one_view.set_extra_style("QToolButton { border-top-right-radius: 0; border-bottom-right-radius: 0; }")
        self.two_views.set_extra_style("QToolButton { border-top-left-radius: 0; border-bottom-left-radius: 0; border-left: none; }")
        self.one_view.clicked.connect(self.show_one_view)
        self.two_views.clicked.connect(self.show_two_views)
        self.align_button = ActionButton(tr("Совместить камеры…"), "align")
        self.align_button.clicked.connect(self.alignment)
        self.remove_camera_button = ActionButton(tr("Убрать камеру 2"), "remove")
        self.remove_camera_button.clicked.connect(self.remove_camera)
        self.relink_button = ActionButton(tr("Найти исходник…"), "search")
        self.relink_button.clicked.connect(self.choose_source)
        self.retry_save = ActionButton(tr("Повторить сохранение"), "retry")
        self.retry_save.clicked.connect(self.retry_persistence)
        for widget in (self.files_button, segment, self.align_button, self.remove_camera_button,
                       self.relink_button, self.retry_save):
            self.header_row.addWidget(widget)
        self.header_row.addStretch()
        self.relink_button.hide()
        self.retry_save.hide()
        layout.addWidget(self.header)
        self.alignment_view = AlignmentView(self)
        self.alignment_view.finished.connect(self.finish_alignment)
        self.alignment_view.primary_changed.connect(self.alignment_primary)
        # Everything below the top bar: the video column and the note panel on its right.
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        column_widget = QWidget(self)
        column = QVBoxLayout(column_widget)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        body.addWidget(column_widget, 1)
        layout.addLayout(body, 1)
        outer, layout = layout, column
        layout.addWidget(self.alignment_view.top)
        # 3. Video.
        self.stage = MulticamStage()
        self.stage.double_clicked.connect(lambda: self.double_click("qt"))
        self.stage.pip_changed.connect(self.pip_changed)
        layout.addWidget(self.stage, 1)
        layout.addWidget(self.alignment_view.bottom)
        # 4. Review panel.
        self.transport = panel(self, (16, 8, 16, 8), "transportPanel")
        row = self.transport.layout()
        self.transport_buttons = {}
        for name, title, action in (("step_back", "|‹", lambda: self.step(-1)), ("back", "−3", lambda: self.seek_delta(-3)),
                                    ("play_pause", "", self.toggle_play),
                                    ("forward", "+3", lambda: self.seek_delta(3)), ("step_forward", "›|", lambda: self.step(1))):
            button = ActionButton(title, "play" if name == "play_pause" else None)
            button.setProperty("transport", True)
            button.setFixedWidth(theme.BUTTON_HEIGHT)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly if name == "play_pause" else Qt.ToolButtonStyle.ToolButtonTextOnly)
            if name == "play_pause":
                button.setObjectName("play")
                button.setIcon(icon("play", theme.ACCENT_TEXT))
            button.clicked.connect(action)
            row.addWidget(button)
            self.transport_buttons[name] = button
        self.time = QLabel("00:00:00 / 00:00:00")
        self.time.setMinimumWidth(0)
        self.time.setStyleSheet("padding: 0 8px;")
        row.addWidget(self.time)
        self.slider = TimelineSlider()
        self.slider.setAccessibleName(tr("Шкала записи"))
        self.slider.sliderPressed.connect(self.scrub_start)
        self.slider.sliderReleased.connect(self.scrub_end)
        self.slider.marker_clicked.connect(self.select_cut)
        row.addWidget(self.slider, 1)
        self.speed = QComboBox()
        for value in (.25, .5, 1., 1.5, 2., 4., 8.):
            self.speed.addItem(f"{value:g}×", value)
        self.speed.setCurrentIndex(2)
        self.speed.setToolTip(tr("Скорость"))
        self.speed.setFixedHeight(theme.BUTTON_HEIGHT)
        self.speed.activated.connect(lambda index: self.change_speed(self.speed.itemData(index)))
        row.addWidget(self.speed)
        self.fullscreen_button = ActionButton(tr("Полный экран"), "fullscreen")
        self.fullscreen_button.set_compact(True)
        self.fullscreen_button.setFixedWidth(theme.BUTTON_HEIGHT)
        self.fullscreen_button.clicked.connect(self.toggle_fullscreen)
        row.addWidget(self.fullscreen_button)
        layout.addWidget(self.transport)
        # 5. Fragments: marks and actions, then the cards.
        self.clip_panel = panel(self, (16, 8, 16, 8), "clipPanel", vertical=True)
        self.clip_controls = ResponsiveRow()
        self.in_button = ActionButton(tr("Начало"), "in", primary=True)
        self.out_button = ActionButton(tr("Конец"), "out")
        self.in_button.clicked.connect(self.mark_in)
        self.out_button.clicked.connect(self.mark_out)
        self.retro = QDoubleSpinBox(self)
        self.retro.hide()
        self.retro.setRange(1, 3600)
        self.retro.setValue(self.owner.retro_seconds.value())
        self.retro.setSuffix(" " + tr("с"))
        self.retro_button = ActionButton("", "retro")
        # A click saves the last N seconds; holding the button or a right click opens the duration menu.
        self.retro_button.setPopupMode(QToolButton.ToolButtonPopupMode.DelayedPopup)
        self.retro_button.clicked.connect(self.mark_retro)
        self.retro_menu = QMenu(self)
        self.retro_menu.aboutToShow.connect(self.fill_retro_menu)
        self.retro_button.setMenu(self.retro_menu)
        self.retro_button.hint = tr("Длительность: удерживайте кнопку или щёлкните правой")
        self.retro_button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.retro_button.customContextMenuRequested.connect(
            lambda point: self.retro_menu.popup(self.retro_button.mapToGlobal(point)))
        self.retro.valueChanged.connect(self.update_retro_text)
        self.update_retro_text()
        self.auto_voice = QCheckBox(tr("Голос после клипа"))
        self.auto_voice.setChecked(self.owner.auto_voice.isChecked())
        self.auto_voice.toggled.connect(self.owner.auto_voice.setChecked)
        self.owner.auto_voice.toggled.connect(self.auto_voice.setChecked)
        self.in_label = QLabel(tr("IN не задан"))
        self.in_label.setStyleSheet(f"color:{theme.ACCENT}; font-weight:600;")
        self.in_label.hide()
        for widget in (self.in_button, self.out_button, self.retro_button, self.auto_voice, self.in_label):
            self.clip_controls.addWidget(widget)
        self.clip_controls.addStretch()
        self.action_buttons = {}
        for name, label, icon_name, callback in (
                ("note", tr("Заметка"), "note", self.open_note),
                ("record", tr("Надиктовать"), "mic", self.record_selected),
                ("voice_stop", tr("Завершить запись"), "stop", lambda: self.owner.voice.stop()),
                ("voice_cancel", tr("Отменить запись"), "cancel", lambda: self.owner.voice.stop("cancel")),
                ("delete", tr("Удалить"), "trash", self.delete_selected),
                ("undo", tr("Отменить"), "undo", self.undo),
                ("export", tr("Экспорт…"), "export", None)):
            button = ActionButton(label, icon_name)
            if callback:
                button.clicked.connect(callback)
            self.clip_controls.addWidget(button)
            self.action_buttons[name] = button
        for name in ("note", "record", "voice_stop", "voice_cancel"):
            self.action_buttons[name].set_icon_in_full(True)  # the design keeps icons on the note and voice buttons
        for order, name in enumerate(("record", "voice_stop", "voice_cancel", "note", "export", "delete", "undo"), 2):
            self.action_buttons[name].shrink_order = order
        self.retro_button.shrink_order = 1
        for order, button in enumerate((self.files_button, self.align_button, self.remove_camera_button,
                                        self.relink_button, self.retry_save), 1):
            button.shrink_order = order
        self.action_buttons["voice_stop"].hide()
        self.action_buttons["voice_cancel"].hide()
        self.action_buttons["record"].setToolTip(tr("Голосовая заметка к выбранному фрагменту"))
        self.export_menu = QMenu(self)
        self.export_selected_action = self.export_menu.addAction(tr("Экспортировать выбранные…"), self.export)
        self.export_all_action = self.export_menu.addAction(tr("Экспортировать всё…"), lambda: self.export(all_cuts=True))
        self.export_all_action.setToolTip(tr("Все фрагменты текущей сессии"))
        self.action_buttons["export"].setMenu(self.export_menu)
        self.action_buttons["export"].setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.export_all_button = self.export_all_action  # The same action, kept under its old name.
        self.clip_panel.layout().addWidget(self.clip_controls)
        self.cuts, self.cut_values = QListWidget(), {}
        setup_card_strip(self.cuts)
        self.cuts.setIconSize(QSize(96, 54))
        self.cuts.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        # A click selects the note and goes to it on the timeline; a double click opens it.
        self.cuts.itemClicked.connect(self.go_to_cut)
        self.cuts.itemDoubleClicked.connect(self.open_cut_note)
        self.cuts.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.cuts.customContextMenuRequested.connect(self.cuts_menu)
        self.cuts.setAccessibleName(tr("Фрагменты"))
        delete_key = QShortcut(QKeySequence(QKeySequence.StandardKey.Delete), self.cuts)
        delete_key.setContext(Qt.ShortcutContext.WidgetShortcut)
        delete_key.activated.connect(self.delete_selected)
        self.clip_panel.layout().addWidget(self.cuts)
        layout.addWidget(self.clip_panel)
        layout = outer
        self.note_panel = NotePanel(self)
        body.addWidget(self.note_panel)
        # Fullscreen controls float over the video (see fullscreen_overlay).
        self.fullscreen_bar = FullscreenBar(self)
        self.clip_card = ClipCard(self)
        self._last_cursor, self._bar_until = None, 0.
        self.clip_panel.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.transport.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.header.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        # Rare settings live in the main menu; these hidden widgets keep the state.
        self.sessions = QComboBox(self)
        self.sessions.setAccessibleName(tr("Записи и сессии"))
        self.sessions.activated.connect(lambda index: self.load_project(self.sessions.itemData(index)))
        self.activity_mode = QComboBox(self)
        for label, value in ((tr('Обычный просмотр'), 'normal'), (tr('Пустые участки: 8×'), 'speed'),
                             (tr('К следующему каякеру'), 'skip')):
            self.activity_mode.addItem(label, value)
        self.activity_mode.currentIndexChanged.connect(self.change_activity_mode)
        self.analyze_button = QPushButton(tr('Анализ записи…'), self)
        self.analyze_button.clicked.connect(self.edit_camera_analysis)
        self.cancel_analysis = QPushButton(tr('Отменить анализ'), self)
        self.cancel_analysis.clicked.connect(lambda: self.cancel_camera_analysis())
        self.activity_status = QLabel(tr('Обычный просмотр'), self)
        self.analysis_status = QLabel(tr('Автопропуск: анализ не запущен'), self)
        self.secondary = QCheckBox(tr('Показывать второй ракурс'), self)
        self.secondary.setChecked(True)
        self.secondary.toggled.connect(self.change_secondary)
        self.single_gpu = QCheckBox(tr('Ускорять один ракурс'), self)
        self.single_gpu.setToolTip(tr('Для одного ракурса использовать вывод обычного плеера. Для двух остаётся совместимый режим.'))
        self.single_gpu.toggled.connect(lambda: self.update_view_bar())
        self.microphone = MicrophoneComboBox(self)
        self.microphone.addItem(tr("Микрофон по умолчанию"), "")
        selected = self.owner.voice.config.get("device_id", "")
        if selected:
            self.microphone.addItem(self.owner.device_combo.currentText(), selected)
            self.microphone.setCurrentIndex(1)
        self.microphone.opening.connect(self.owner.request_microphones)
        self.microphone.activated.connect(self.choose_microphone)
        self.voice_status = QLabel(tr("Голосовая заметка к выбранному фрагменту"), self)
        for widget in (self.sessions, self.activity_mode, self.analyze_button, self.cancel_analysis, self.activity_status,
                       self.analysis_status, self.secondary, self.single_gpu, self.microphone, self.voice_status):
            widget.hide()
        # Export progress: one line in the status bar.
        self.export_panel = ExportStatusPanel(self, compact=True)
        self.export_panel.cancel_requested.connect(self.owner.processing.cancel_exports)
        self.owner.statusBar().addPermanentWidget(self.export_panel, 1)
        # Autoskip is chosen in the menu: this line shows that it runs and what it does now.
        # It sits in the same place and frame as the export line, left of it.
        self.autoskip_badge = AutoskipStatusPanel(self)
        self.autoskip_badge.turn_off.connect(self.turn_off_autoskip)
        self.owner.statusBar().insertPermanentWidget(0, self.autoskip_badge, 1)
        # Camera analysis runs for a long time: its progress sits in the same place.
        self.analysis_panel = StatusLinePanel(self, tr("Анализ"), tr("Отменить"))
        self.analysis_panel.action.connect(self.analysis_panel_action)
        self.owner.statusBar().insertPermanentWidget(0, self.analysis_panel, 1)
        self._analysis_shown = None  # what the panel reports: 'busy', 'done' or an error message
        self._analysis_done_at = 0.
        self._analysis_cancelled = False
        self.chrome = [self.header, self.transport, self.clip_panel]
        self.install_menus()
        self.bind_shortcuts()

    # Rare settings in the main menu -------------------------------------

    def install_menus(self):
        """Add the review's rare controls to the main window menus; removed again on close."""
        owner, self._menu_actions = self.owner, []

        def keep(menu, action):
            self._menu_actions.append((menu, action))
            return action

        file_menu = owner.file_menu
        catalog = QAction(str(tr("Каталог тренировок…")), self)
        remember(catalog, "setText", tr("Каталог тренировок…"))
        catalog.triggered.connect(owner.show_catalog)
        file_menu.insertAction(file_menu.actions()[0] if file_menu.actions() else None, catalog)
        keep(file_menu, catalog)
        self.recent_menu = QMenu(tr("Недавние записи"), self)
        self.recent_menu.aboutToShow.connect(self.fill_recent_menu)
        first = file_menu.actions()[1] if len(file_menu.actions()) > 1 else None
        recent = self.recent_menu.menuAction()
        file_menu.insertAction(first, recent)
        keep(file_menu, recent)
        for label, callback in ((tr("Следующая запись"), lambda: self.adjacent_session(1)),
                                (tr("Предыдущая запись"), lambda: self.adjacent_session(-1))):
            action = QAction(str(label), self)
            remember(action, "setText", label)
            action.triggered.connect(callback)
            file_menu.insertAction(first, action)
            keep(file_menu, action)
        menu = owner.autoskip_menu
        menu.aboutToShow.connect(self.refresh_autoskip_menu)
        keep(menu, menu.addSeparator())
        self.activity_actions = QActionGroup(self)
        for index in range(self.activity_mode.count()):
            action = QAction(self.activity_mode.itemText(index), self)
            action.setCheckable(True)
            action.triggered.connect(lambda checked=False, value=index: self.activity_mode.setCurrentIndex(value))
            self.activity_actions.addAction(action)
            menu.addAction(action)
            keep(menu, action)
        keep(menu, menu.addSeparator())
        self.cancel_analysis_action = keep(menu, menu.addAction(tr("Отменить анализ"), self.analysis.cancel))
        self.activity_status_action = keep(menu, menu.addAction(""))
        self.analysis_status_action = keep(menu, menu.addAction(""))
        for action in (self.activity_status_action, self.analysis_status_action):
            action.setEnabled(False)
        notes = owner.notes_menu
        self.microphone_menu = QMenu(tr("Микрофон"), self)
        self.microphone_menu.aboutToShow.connect(self.fill_microphone_menu)
        notes.insertMenu(notes.actions()[0] if notes.actions() else None, self.microphone_menu)
        keep(notes, self.microphone_menu.menuAction())
        self.single_gpu_action = QAction(str(tr("Ускорять один ракурс")), self)
        remember(self.single_gpu_action, "setText", tr("Ускорять один ракурс"))
        self.single_gpu_action.setCheckable(True)
        self.single_gpu_action.setToolTip(str(self.single_gpu.toolTip()))
        self.single_gpu_action.toggled.connect(self.single_gpu.setChecked)
        owner.settings_menu.addAction(self.single_gpu_action)
        keep(owner.settings_menu, self.single_gpu_action)
        self.refresh_autoskip_menu()

    def remove_menus(self):
        for menu, action in getattr(self, "_menu_actions", []):
            menu.removeAction(action)
        self._menu_actions = []
        try:
            self.owner.autoskip_menu.aboutToShow.disconnect(self.refresh_autoskip_menu)
        except (RuntimeError, TypeError):
            pass

    def fill_recent_menu(self):
        self.recent_menu.clear()
        if not self.sessions.count():
            action = self.recent_menu.addAction(tr("Записей пока нет"))
            action.setEnabled(False)
        for index in range(self.sessions.count()):
            action = self.recent_menu.addAction(self.sessions.itemText(index))
            action.setCheckable(True)
            action.setChecked(index == self.sessions.currentIndex() and self.project is not None)
            action.triggered.connect(lambda checked=False, value=index: self.choose_session(value))

    def choose_session(self, index):
        if self.busy():
            self.statusBar().showMessage(self.busy_reason() or tr("Дождитесь завершения текущей операции"))
            return
        self.sessions.setCurrentIndex(index)
        self.load_project(self.sessions.itemData(index))

    def refresh_autoskip_menu(self):
        if not hasattr(self, "activity_actions"):
            return
        for index, action in enumerate(self.activity_actions.actions()):
            action.setText(self.activity_mode.itemText(index))
            action.setChecked(index == self.activity_mode.currentIndex())
        self.cancel_analysis_action.setEnabled(self.cancel_analysis.isEnabled())
        self.activity_status_action.setText(str(tr("Сейчас: {v0}").format(v0=self.activity_status.text())))
        self.analysis_status_action.setText(self.analysis_status.text())

    def fill_microphone_menu(self):
        self.owner.request_microphones()
        self.microphone_menu.clear()
        combo = self.owner.device_combo
        current = self.owner.voice.config.get("device_id", "")
        group = QActionGroup(self.microphone_menu)
        for index in range(combo.count()):
            action = self.microphone_menu.addAction(combo.itemText(index))
            action.setCheckable(True)
            action.setChecked(combo.itemData(index) == current)
            action.setEnabled(not self.owner.voice.busy)
            group.addAction(action)
            action.triggered.connect(lambda checked=False, value=index: self.choose_owner_microphone(value))

    def choose_owner_microphone(self, index):
        combo = self.owner.device_combo
        value = combo.itemData(index)
        combo.setCurrentIndex(index)
        self.owner.save_voice_settings()
        found = self.microphone.findData(value)
        if found < 0:
            self.microphone.addItem(combo.itemText(index), value)
            found = self.microphone.count() - 1
        self.microphone.setCurrentIndex(found)

    def update_retro_text(self):
        self.retro_button.setText(tr("Последние {v0} с").format(v0=f"{self.retro.value():g}"))
        self.clip_controls.fit()

    def fill_retro_menu(self):
        self.retro_menu.clear()
        for seconds_value, action_name in ((10, "retro_10"), (20, "retro_20"), (30, "retro_30")):
            key = self.bindings.get(action_name, "")
            action = self.retro_menu.addAction(str(tr("{v0} с").format(v0=seconds_value)) + (f"\t{key}" if key else ""))
            action.setCheckable(True)
            action.setChecked(self.retro.value() == seconds_value)
            action.triggered.connect(lambda checked=False, value=seconds_value: self.retro.setValue(value))
        self.retro_menu.addSeparator()
        self.retro_menu.addAction(tr("Другая длительность…"), self.ask_retro)

    def ask_retro(self):
        value, ok = QInputDialog.getDouble(self, tr("Последние секунды"), tr("Сколько последних секунд сохранять"),
                                           self.retro.value(), 1, 3600, 1)
        if ok:
            self.retro.setValue(value)

    def open_catalog_item(self, value, training):
        """From the catalog: open the training, then select and show the fragment."""
        if self.busy():
            return self.busy_reason() or str(tr("Дождитесь завершения текущей операции"))
        if training and training.get("legacy"):
            self.load_project(training["legacy"])
            return None
        project_id = (training or {}).get("id") or value.get("project_id")
        if self.project and self.project["id"] == project_id:
            self.focus_catalog_cut(value.get("cut_id"))
        else:
            self._catalog_focus = value.get("cut_id")
            self.load_project(project_id)
        return None

    def focus_catalog_cut(self, cut_id):
        cut = next((item for item in (self.project or {}).get("cuts", []) if item["id"] == cut_id), None)
        if cut is None:
            return
        self.select_cut(cut_id)
        self.seek(seconds(cut["begin"]))

    def training_details_saved(self, value):
        if self.project and self.project["id"] == value["id"]:
            self.project.update(name=value["name"], spot=value["spot"])
        self.submit("list", "multicam_projects")

    def select_cut(self, cut_id):
        """A click on a timeline mark selects that fragment's card."""
        for row in range(self.cuts.count()):
            item = self.cuts.item(row)
            if self.cut_of(item)["id"] == cut_id:
                self.cuts.setCurrentItem(item, QItemSelectionModel.SelectionFlag.ClearAndSelect)
                self.cuts.scrollToItem(item)
                return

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
            "voice_record": self.record_selected, "note_panel": self.toggle_note_panel}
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
        from freestyle_video_player.ui.window import ACTION_NAMES
        for name, button in self.transport_buttons.items():
            text = str(ACTION_NAMES[name])
            if self.bindings.get(name):
                text += f" ({self.bindings[name]})"
            button.setToolTip(text)
        for button, action in ((self.in_button, "mark_in"), (self.out_button, "mark_out"), (self.retro_button, "retro"),
                               (self.action_buttons["note"], "note_panel"), (self.action_buttons["record"], "voice_record"), (self.action_buttons["voice_stop"], "voice_stop"),
                               (self.action_buttons["voice_cancel"], "voice_cancel"), (self.action_buttons["undo"], "undo")):
            button.set_key(self.bindings.get(action, "") if action not in ("undo", "voice_stop", "voice_cancel") else "")
            if action in ("undo", "voice_stop", "voice_cancel") and self.bindings.get(action):
                button.setToolTip(f"{button.text()} ({self.bindings[action]})")
        self.fullscreen_button.setToolTip(f"{tr('Полный экран')} ({self.bindings.get('fullscreen', '')})")
        self.update_view_bar()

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
        if (self.note_panel.isVisible() and event.type() in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress)
                and isinstance(watched, NativeWidgets.QWidget) and watched.window() is self.window()
                and event.key() == Qt.Key.Key_Escape and not event.modifiers()):
            # Esc closes the note panel first and only then leaves fullscreen.
            event.accept()
            if event.type() == QEvent.Type.KeyPress:
                self.note_panel.close_panel()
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
            self._catalog_focus = None
            self.statusBar().showMessage(tr("Не сохранено: {v0}").format(v0=event["error"]))
            dialog = self.owner._note_dialog
            if isinstance(purpose, tuple) and purpose[0] == "retime" and dialog and dialog.cut and dialog.cut["id"] == purpose[1]:
                dialog.cut_retimed(None, event["error"])
            if isinstance(purpose, tuple) and purpose[0] == "retime":
                self.note_panel.cut_retimed(None, event["error"])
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
                item.setToolTip(item.text())
                fields = (clip.get("note") or {}).get("fields", {})
                item.setData(CARD_ROLE, (item.text().split("\n")[0][:12], *self.card_lines(fields)))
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
            self.show_clip_card(value)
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
            self.note_panel.cut_retimed(cut)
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
        self.stage.configure(project["primary"], project["pip"], self.isFullScreen(), self.secondary.isChecked())
        if self.controller:
            self.controller.set_project(project)
        self.analysis.load(project)
        self.refresh_cuts()
        self.sessions.setCurrentIndex(max(0, self.sessions.findData(project["id"])))
        dated = all(track.get("recorded_at") is not None for track in project["tracks"])
        self.align_button.setToolTip(tr("Сдвиг камеры 2: {v0}").format(v0=clock_text(project["offset"], True)) +
            ("" if dated else " · " + tr("Проверьте совмещение вручную")))
        self.update_camera_controls()
        focus, self._catalog_focus = getattr(self, "_catalog_focus", None), None
        if focus:
            self.focus_catalog_cut(focus)

    def update_camera_controls(self):
        """«Совместить камеры…» and «Убрать камеру 2» appear only with a second camera."""
        two = self.cameras == 2
        self.align_button.setVisible(two)
        self.remove_camera_button.setVisible(two)
        self.files_button.setToolTip(tr("Части записи и файлы камер") if self.project else tr("Открыть записи тренировки"))
        self.two_views.setToolTip(tr("Показать обе камеры") if two else tr("Добавить записи второй камеры к этой сессии"))
        self.one_view.setToolTip(tr("Показать только основную камеру"))
        self.analyze_button.setText(tr('Анализ основной камеры…') if two else tr('Анализ записи…'))
        self.voice_status.setText(tr("Общая заметка для обоих ракурсов") if two else tr("Голосовая заметка к выбранному фрагменту"))
        self.header_row.fit()
        self.update_view_bar()

    def choose_files(self):
        """Without a recording: choose videos. With one: the parts and camera files."""
        if self.project is None:
            self.owner.choose_file()
        else:
            self.files(False)

    def show_one_view(self):
        if self.cameras == 2:
            self.secondary.setChecked(False)
        self.update_view_bar()

    def show_two_views(self):
        if self.cameras == 2:
            self.secondary.setChecked(True)
        else:
            self.add_camera()
        self.update_view_bar()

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
        self._rebuilding_cuts = True
        try:
            self._refresh_cuts()
        finally:
            self._rebuilding_cuts = False
        self.sync_note_panel()

    def _refresh_cuts(self):
        selected = {self.cut_of(item)["id"] for item in self.cuts.selectedItems()}
        select_first = not self.cuts.count() or bool(selected)
        current = self.cuts.currentItem()
        current_id = self.cut_of(current)["id"] if current else None
        self.cuts.clear()
        self.cut_values = {}
        rows = {}
        # Cards read left to right in recording order, like the marks on the scale.
        for cut in sorted(self.project.get("cuts", []), key=lambda value: seconds(value["begin"])):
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
            item.setToolTip(text)
            item.setData(CARD_ROLE, self.card_data(cut))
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
        self.update_markers()

    def card_data(self, cut):
        """Card text: start time, the kayaker above, the trick below (or «Заполнить» / «Без трюка»)."""
        fields = (cut["clip"].get("note") or {}).get("fields", {})
        title, subtitle, unfilled = self.card_lines(fields)
        cameras = recorded_cameras(cut["spans"])
        if len(cut["spans"]) > 1 and len(cameras) == 1:
            subtitle = " · ".join(value for value in (subtitle, str(tr("Только камера {v0}").format(v0=cameras[0] + 1))) if value)
        begin = seconds(cut["begin"])
        start = clock_text(begin)[3:] if begin < 3600 and begin >= 0 else clock_text(begin)
        return (start, title, subtitle, unfilled)

    def card_lines(self, fields):
        """(kayaker, trick line, unfilled): an empty name shows the default one the note gets on saving."""
        trick, athlete = (fields.get("trick") or "").strip(), (fields.get("athlete") or "").strip()
        unfilled = not self.note_filled(fields)
        settings = getattr(self.owner.voice, "note_settings", None) or {}
        athlete = athlete or settings.get("default_athlete", "")
        below = trick or (str(tr("Заполнить")) if unfilled else str(tr("Без трюка")))
        return athlete, below, unfilled

    def note_filled(self, fields):
        from freestyle_video_player.domain.notes import validate_required_fields
        try:
            validate_required_fields(fields, getattr(self.owner.voice, "note_settings", None))
        except ValueError:
            return False
        return True

    def update_markers(self):
        if self.legacy_source or not self.project:
            self.slider.set_markers([])
            return
        selected = {self.cut_of(item)["id"] for item in self.cuts.selectedItems()}
        self.slider.set_markers([(round(float(seconds(cut["begin"])) * 1000),
                                  bool(((cut["clip"].get("note") or {}).get("fields") or {}).get("trick", "").strip()),
                                  cut["id"], cut["id"] in selected) for cut in self.project.get("cuts", [])])

    def update_presence(self):
        """The thin highlight on the scale: where the camera analysis saw a kayaker."""
        analysis, project = self.analysis, self.project
        if not project or self.legacy_source or not analysis.project or analysis.project.get("id") != project.get("id"):
            self.slider.set_presence([])
            return
        cameras = [camera for camera in range(len(project["tracks"])) if camera not in analysis.invalid
                   and camera < len(analysis.project["tracks"]) and camera < len(analysis.runs)
                   and analysis.project["tracks"][camera] == project["tracks"][camera]]
        key = (project.get("offset"), tuple((camera, tuple((id(run), run["covered_until"], len(run["intervals"])) if run else None
                                                       for run in analysis.runs[camera])) for camera in cameras))
        if key == getattr(self, "_presence_key", None):
            return
        self._presence_key = key
        from freestyle_video_player.domain.multicam import presence_spans
        self.slider.set_presence([(round(begin * 1000), round(end * 1000))
                                  for begin, end in presence_spans(project, analysis.runs, cameras)])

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

    def go_to_cut(self, item):
        if self.legacy_source or not self.project or QApplication.keyboardModifiers() & (
                Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.MetaModifier):
            return  # Ctrl/Shift only add to the selection
        self.seek(seconds(self.cut_of(item)["begin"]))

    def open_cut_note(self, item):
        self.open_note_for(self.cut_of(item))

    def mark_in(self):
        if self.note_panel.isVisible() and self.note_panel.cut and self.controller:
            self.note_panel.set_bound("begin", seconds(self.controller.position))
            return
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
        if self.note_panel.isVisible() and self.note_panel.cut and self.controller:
            self.note_panel.set_bound("end", seconds(self.controller.position))
            return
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
        if cut and not self.legacy_source:
            self.pause()
            self.note_panel.open_for(cut)
            self.note_panel_opened()
        elif cut:
            self.pause()
            self.owner.open_note(cut["clip"], parent=self)
        else:
            self.statusBar().showMessage(tr('Выберите фрагмент для заметки'))

    def open_note_for(self, cut):
        for row in range(self.cuts.count()):
            if self.cut_of(self.cuts.item(row))["id"] == cut["id"]:
                self.cuts.setCurrentItem(self.cuts.item(row), QItemSelectionModel.SelectionFlag.ClearAndSelect)
        self.open_note()

    def quick_note(self, cut, field, value):
        self.note_panel.quick(cut, field, value)

    def show_clip_card(self, cut):
        """After a fragment is saved in fullscreen: a short card with frequent tricks, kayakers and the grade."""
        if not self.isFullScreen() or self.note_panel.isVisible() or self.alignment_view.active:
            return
        if not self.note_panel.suggestions.get("tricks"):
            self.note_panel.voice_request_suggestions()
        rows = [row for row in range(self.cuts.count()) if self.cut_of(self.cuts.item(row))["id"] == cut["id"]]
        self.clip_card.show_for(cut, rows[0] + 1 if rows else self.cuts.count())
        self.update_overlays()

    def update_overlays(self):
        """Fullscreen: the bottom bar appears on mouse movement and hides after 2.5 s without it."""
        from PySide6.QtGui import QCursor
        bar, card = self.fullscreen_bar, self.clip_card
        allowed = (self.isFullScreen() and not self._closed and not self.alignment_view.active
                   and not self.note_panel.isVisible())
        if not allowed:
            bar.hide()
            card.dismiss()
            return
        now, cursor = time.monotonic(), QCursor.pos()
        if self._last_cursor is None:
            self._last_cursor = cursor
        elif cursor != self._last_cursor:
            self._last_cursor, self._bar_until = cursor, now + 2.5
        area = QRect(self.owner.mapToGlobal(QPoint(0, 0)), self.owner.size())
        if now < self._bar_until or bar.hovered() or card.hovered() or bar.slider.isSliderDown():
            bar.place(area)
            bar.sync()
            if not bar.isVisible():
                bar.show()
                bar.raise_()
        else:
            bar.hide()
        if card.isVisible():
            card.place(area, bar.isVisible())

    def toggle_note_panel(self):
        if self.note_panel.isVisible():
            self.note_panel.close_panel()
        else:
            self.open_note()

    def note_panel_opened(self):
        self.refresh_chrome()
        field = self.note_panel.athlete if not self.note_panel.athlete.text() else self.note_panel.trick
        field.setFocus(Qt.FocusReason.OtherFocusReason)

    def note_panel_closed(self):
        self.refresh_chrome()
        focus_video_surface(self.stage.cards[self.stage.primary].surface)

    def sync_note_panel(self):
        """The open panel follows the selected card."""
        if getattr(self, "_rebuilding_cuts", False) or not hasattr(self, "note_panel"):
            return
        panel = self.note_panel
        if not panel.isVisible():
            return
        ids = {cut["id"] for cut in (self.project or {}).get("cuts", [])}
        if panel.cut and panel.cut["id"] not in ids:
            panel.cut_removed(ids)
            return
        cut = self.selected_cut()
        if cut:
            panel.show_cut(cut)
        panel.title.setText(panel.counter()) if panel.cut else None

    def focus_cut(self, row):
        """Select a card and show its start (the note panel's previous / next)."""
        item = self.cuts.item(row)
        self.cuts.setCurrentItem(item, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        self.cuts.scrollToItem(item)
        cut = self.cut_of(item)
        if self.controller and not self.legacy_source:
            self.pause()
            self.seek(float(seconds(cut["begin"])))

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
            self.statusBar().showMessage(str(error))

    def consume_voice(self, event):
        self.note_panel.consume(event)
        if event["kind"] in ("voice_state", "voice_message", "voice_error"):
            self.voice_status.setText(event["message"])
            self.statusBar().showMessage(event["message"])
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
        selected = available and bool(self.project and self.cuts.selectedItems())
        all_enabled = available and bool(self.project and self.project.get("cuts"))
        self.export_selected_action.setEnabled(selected)
        self.export_all_action.setEnabled(all_enabled)
        button = self.action_buttons["export"]
        button.setEnabled(selected or all_enabled)
        text = tr("Экспорт идёт…") if processing.export_busy else tr("Экспорт…")
        if button.text() != str(text):
            button.setText(text)
        progress = processing.export_progress
        reason = tr("Идёт запись аудиозаметки") if self.owner.voice.busy or self.owner._voice_pending else tr("Распознаётся аудиозаметка")
        self.export_panel.apply(progress.snapshot() if progress else None, reason)

    def pause(self):
        self.restore_activity_speed()
        if self.controller:
            self.controller.pause()
        self.owner.user_transport_changed()

    def toggle_play(self):
        self.mark_transport()
        if not self.controller or not self.project or self.owner.voice.busy or self.controller.aligning:
            return
        self.owner.user_transport_changed()
        self.restore_activity_speed()
        if self.controller.playing:
            self.controller.pause()
        else:
            self.controller.play()

    def seek(self, at):
        self.mark_transport()
        if self.controller and not self.controller.aligning:
            self.restore_activity_speed()
            self.owner.user_transport_changed()
            self.controller.seek(at)

    def seek_delta(self, delta):
        if self.controller:
            self.seek(self.controller.position + delta)

    def step(self, delta):
        self.mark_transport()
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

    def scrub_to(self, value):
        self.seek(value / 1000)
        if self.controller and getattr(self, "_scrub_playing", False) and not self.owner.voice.busy:
            self.controller.play()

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
        aligning = bool(self.controller and self.controller.aligning)
        visible = (self.cameras == 2 and self.secondary.isChecked()) or aligning
        if self.one_view.isChecked() == visible or self.two_views.isChecked() != visible:
            self.one_view.setChecked(not visible)
            self.two_views.setChecked(visible)
            self.one_view.refresh_icon()
            self.two_views.refresh_icon()
        self.one_view.setEnabled(not aligning)
        self.two_views.setEnabled(not aligning and (self.cameras == 2 or self.project is not None))
        self.single_gpu.setEnabled(not self._closing and not self.owner.voice.busy)
        if getattr(self, "single_gpu_action", None):
            self.single_gpu_action.setEnabled(self.single_gpu.isEnabled())
            self.single_gpu_action.setChecked(self.single_gpu.isChecked())

    def change_activity_mode(self):
        self.restore_activity_speed()
        self.save_state()
        mode = self.activity_mode.currentData()
        if mode == 'normal':
            self.statusBar().showMessage(tr('Автопропуск выключен'), 5000)
        else:
            self.statusBar().showMessage(self.autoskip_start_message(), 10000)
        self.apply_activity()

    def autoskip_start_message(self):
        """Say at once whether the chosen autoskip can work, and what it waits for."""
        label = self.activity_mode.currentText()
        camera = self.stage.primary
        if not self.project or not self.controller:
            return str(tr('Автопропуск «{v0}» начнётся, когда откроется запись').format(v0=label))
        if camera in self.analysis.invalid:
            return str(tr('Автопропуск не работает: исходник изменился. Запустите анализ заново: Автопропуск → Область и анализ…'))
        runs = self.analysis.runs[camera] if camera < len(self.analysis.runs) else []
        if not any(runs):
            if self.analysis.busy:
                return str(tr('Автопропуск «{v0}» включён: идёт анализ, пропуск начнётся на проверенных участках').format(v0=label))
            return str(tr('Автопропуск не может начаться: нет результатов анализа. Запустите Автопропуск → Область и анализ…'))
        if not self.controller.playing:
            return str(tr('Автопропуск «{v0}» включён: начнётся при воспроизведении').format(v0=label))
        return str(tr('Автопропуск «{v0}» включён').format(v0=label))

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
        self._analysis_cancelled, self._analysis_shown = False, None
        if not usable_model(self.owner.processing.settings.get('model_path')) and not self.owner.need_model('yolo11s-seg'):
            self.analysis_panel.apply(tr('Нужна модель поиска каякера: «Настройки → Модели…»'), problem=True,
                                      title=tr('Анализ не запущен'), button=tr('Скрыть'))
            self._analysis_shown = 'error'
            self.update_analysis_panel()
            return
        try:
            self.analysis.analyze(camera, dialog.values(), dialog.start.currentData(), self.owner.processing.settings.get('model_path'))
        except (RuntimeError, ValueError, OSError) as error:
            self.statusBar().showMessage(str(error))
            self.analysis_panel.apply(str(error), problem=True, title=tr('Анализ не запущен'), button=tr('Скрыть'))
            self._analysis_shown = 'error'
        self.update_analysis_panel()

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
        self.update_autoskip_badge(mode, reason)

    AUTOSKIP_PROBLEMS = ('Исходник изменился', 'Нет результатов анализа', 'Этот участок ещё не проверен',
                         'Недостоверные кадры — просмотр без пропуска')

    def update_autoskip_badge(self, mode, reason):
        badge = getattr(self, "autoskip_badge", None)
        if badge is None:
            return
        if mode == 'normal':
            badge.hide()
            return
        camera = self.stage.primary
        runs = self.analysis.runs[camera] if camera < len(self.analysis.runs) else []
        if self.project and not any(runs) and not self.analysis.busy and camera not in self.analysis.invalid:
            reason = tr('Нет результатов анализа')  # whatever else happens, it cannot skip anything
        problem = str(reason) in {str(tr(value)) for value in self.AUTOSKIP_PROBLEMS}
        badge.apply(reason, problem, tr('Режим: {v0}. Выключить: Автопропуск → Обычный просмотр').format(
            v0=self.activity_mode.currentText()))

    def update_analysis_panel(self):
        """Progress while the camera analysis runs, then its result until dismissed (errors) or for a few seconds."""
        panel, analysis = self.analysis_panel, self.analysis
        task = analysis.active or next(iter(analysis.queue), None) or {}
        # Loading saved results also keeps the analysis busy for a moment: that is not a run.
        running = bool(analysis.active or analysis.queue
                       or any(context[0] == 'prepare' for context in analysis.requests.values()))
        if running and not self._analysis_cancelled:
            camera = task.get('camera', self.stage.primary)
            parts = self.project['tracks'][camera]['parts'] if self.project else []
            runs = analysis.runs[camera] if camera < len(analysis.runs) else []
            total = sum(float(seconds(part['duration'])) for part in parts) or 1.
            checked = sum(max(0., min(float(seconds(part['duration'])), run['covered_until']) - run['start'])
                          for part, run in zip(parts, runs) if run)
            done = sum(bool(run and run['state'] == 'complete') for run in runs)
            paused = analysis.pause.is_set()
            reason = tr('проверено {v0} из {v1} · частей {v2}/{v3}').format(
                v0=clock_text(checked), v1=clock_text(total), v2=done, v3=len(parts))
            if analysis.active and analysis.active.get('op') == 'model':
                reason = tr('загружается модель…')
            if paused:
                reason += tr(' · пауза, пока идёт экспорт или запись заметки')
            panel.apply(reason, title=tr('Анализ камеры {v0}').format(v0=camera + 1), value=min(1., checked / total),
                        button=tr('Отменить'), paused=paused, tooltip=tr('Автопропуск работает на уже проверенных участках'))
            self._analysis_shown = 'busy'
        elif running:
            panel.apply(tr('завершаем текущий участок…'), title=tr('Отменяем анализ'), button=tr('Отменить'), paused=True)
        elif self._analysis_cancelled and self._analysis_shown in ('busy', 'cancelled'):
            if self._analysis_shown == 'busy':
                panel.apply(tr('проверенные участки сохранены; анализ можно продолжить с текущей позиции'),
                            title=tr('Анализ отменён'), button=tr('Скрыть'), paused=True)
                self._analysis_shown, self._analysis_done_at = 'cancelled', time.monotonic()
            elif time.monotonic() - self._analysis_done_at > 8:
                self.dismiss_analysis_panel()
        elif analysis.message and self._analysis_shown != analysis.message and self._analysis_shown != 'dismissed':
            panel.apply(analysis.message, problem=True, title=tr('Анализ остановлен'), button=tr('Скрыть'))
            self._analysis_shown = analysis.message
        elif self._analysis_shown == 'busy':
            panel.apply(tr('автопропуск может работать на проверенных участках'), title=tr('✓ Анализ завершён'), button=tr('Скрыть'))
            self._analysis_shown, self._analysis_done_at = 'done', time.monotonic()
        elif self._analysis_shown == 'done' and time.monotonic() - self._analysis_done_at > 8:
            self.dismiss_analysis_panel()

    def analysis_panel_action(self):
        if self._analysis_shown == 'busy':
            self.cancel_camera_analysis()
        else:
            self.dismiss_analysis_panel()

    def cancel_camera_analysis(self):
        self._analysis_cancelled = True
        self.analysis.cancel()

    def dismiss_analysis_panel(self):
        self.analysis_panel.hide()
        self._analysis_cancelled = False
        self._analysis_shown = 'dismissed' if self.analysis.message else None

    def turn_off_autoskip(self):
        index = self.activity_mode.findData('normal')
        if index >= 0:
            self.activity_mode.setCurrentIndex(index)

    def pip_changed(self, value):
        # Size and place of the second video are set by dragging in fullscreen.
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
        notes = self.note_panel.isVisible() and not aligning
        for widget in self.chrome:
            # With the note panel open in fullscreen, the transport and the cards return under the video.
            widget.setVisible(not aligning and (not fullscreen or notes and widget is not self.header))
        self.clip_controls.setVisible(not fullscreen)
        for name in ("note", "record", "delete"):
            # The panel has its own dictation, deletion and close buttons.
            self.action_buttons[name].setVisible(not notes and (name != "record" or not self.owner.voice.busy))
        self.note_panel.refresh_mode()
        self.clip_controls.fit()
        self.update_camera_controls()

    def window_state_changed(self):
        if not hasattr(self, "chrome") or self._closed:
            return
        fullscreen = self.isFullScreen()
        self._chrome_fullscreen = fullscreen
        self.refresh_chrome()
        from PySide6.QtGui import QCursor
        self._last_cursor, self._bar_until = QCursor.pos(), 0.  # only the picture until the mouse moves
        self.update_overlays()
        self.stage.configure(self.stage.primary, self.stage.pip, fullscreen)
        focus_video_surface(self.stage.cards[self.stage.primary].surface)
        self.update_view_bar()
        # A native video view resized while paused may keep a black or stale picture
        # (seen on macOS): once the window settles, draw the paused frame again.
        if sys.platform == "darwin":
            self.schedule_paused_redraw((600, 1800))

    def fullscreen_settled(self):
        """The owner's macOS fullscreen animation has finished: the view has its final size."""
        if sys.platform == "darwin":
            self.schedule_paused_redraw((100, 1000))

    def schedule_paused_redraw(self, delays):
        marks = getattr(self, "_transport_marks", 0)
        for delay in delays:
            QTimer.singleShot(delay, lambda: self.redraw_paused_frame(marks))

    def mark_transport(self):
        self._transport_marks = getattr(self, "_transport_marks", 0) + 1

    def redraw_paused_frame(self, marks):
        controller = self.controller
        if (self._closed or self._switching_output or not controller or not self.project or controller.playing
                or controller.aligning or getattr(self, "_transport_marks", 0) != marks):
            return  # the user moved on: their own seek or play draws the picture
        self.paused_redraws = getattr(self, "paused_redraws", 0) + 1  # reported by the native probe
        controller.seek(controller.position)

    def tick(self):
        if self._closed or self._switching_output:
            return
        if getattr(self, "_chrome_fullscreen", False) != self.isFullScreen():
            # macOS reports the state change while it still animates: apply the chrome once it is real.
            self.window_state_changed()
        for row in (self.header_row, self.clip_controls):
            row.refit_if_changed()
        self.source_files.poll()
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
                self.update_overlays()
            except (RuntimeError, ValueError, OSError) as error:
                self.backend_error(str(error))
        self.in_label.setText(("● " + str(tr("Начало: {v0}").format(v0=clock_text(self.draft, True)))) if self.draft is not None else tr("IN не задан"))
        self.in_label.setVisible(self.draft is not None)
        self.in_button.setEnabled(self.can_mark())
        for button in self.transport_buttons.values():
            button.setEnabled(bool(self.project and self.controller))
        playing = bool(self.controller and self.controller.playing)
        play = self.transport_buttons["play_pause"]
        if getattr(play, "_shown", None) != playing:
            play._shown = playing
            play.setIcon(icon("pause" if playing else "play", theme.ACCENT_TEXT))
        self.out_button.setEnabled(self.can_mark() and self.draft is not None)
        self.microphone.setEnabled(not self.owner.voice.busy)
        recording, notes = bool(self.owner.voice.busy), self.note_panel.isVisible()
        state = (recording, notes)
        if getattr(self, "_record_buttons", None) != state:
            # While a voice note is recorded, «Завершить» and «Отменить» take the place of «Надиктовать»;
            # with the note panel open they are in the panel.
            self._record_buttons = state
            self.action_buttons["record"].setVisible(not recording and not notes)
            self.action_buttons["voice_stop"].setVisible(recording and not notes)
            self.action_buttons["voice_cancel"].setVisible(recording and not notes)
            self.clip_controls.fit()
        if notes:
            self.note_panel.refresh_record()

        self.update_view_bar()
        self.refresh_export_controls()
        self.analysis.poll(bool(self.owner.voice.busy or self.owner.voice.job or self.owner.processing.export_busy))
        self.apply_activity()
        self.relink_button.setVisible(bool(self.legacy_source or any(not s["available"] for s in self.source_files.sources)))
        if time.monotonic() - self._last_activity_update >= .1:
            self._last_activity_update = time.monotonic()
            self.header_row.fit()
            self.analyze_button.setEnabled(bool(self.project and not self.analysis.busy and not self._closing))
            self.cancel_analysis.setEnabled(self.analysis.busy and not self._closing)
            camera = self.stage.primary
            runs = self.analysis.runs[camera]
            checked = sum(max(0., min(float(seconds(part['duration'])), run['covered_until']) - run['start'])
                          for part, run in zip(self.project['tracks'][camera]['parts'] if self.project else [], runs) if run)
            self.analysis_status.setText(self.analysis.message or tr('Камера {v0}: обработано {v1} · частей {v2}/{v3}').format(
                v0=camera + 1, v1=clock_text(checked), v2=sum(bool(run and run['state'] == 'complete') for run in runs), v3=len(runs)))
            self.update_analysis_panel()
            self.update_presence()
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
        self.note_panel.flush()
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
        for overlay in (self.fullscreen_bar, self.clip_card):
            overlay.hide()
            overlay.deleteLater()
        self.remove_menus()
        self.owner.statusBar().removeWidget(self.export_panel)
        self.owner.statusBar().removeWidget(self.autoskip_badge)
        self.owner.statusBar().removeWidget(self.analysis_panel)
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
