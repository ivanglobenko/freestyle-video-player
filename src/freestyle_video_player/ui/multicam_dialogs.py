"""Camera parts and independent matching-frame previews."""

from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QAbstractItemView, QFileDialog, QHBoxLayout, QListWidget, QListWidgetItem, QVBoxLayout

from freestyle_video_player.application.i18n import tr
from freestyle_video_player.application.player import Phase
from freestyle_video_player.application.worker_service import WorkerService
from freestyle_video_player.domain.multicam import (automatic_offset, clock_text, parse_clock,
    track_from_recordings, validate_project)
from freestyle_video_player.ui.localized_widgets import (QCheckBox, QDialog, QDialogButtonBox,
    QFormLayout, QLabel, QLineEdit, QPushButton)
from freestyle_video_player.workers.multicam import multicam_probe_main


class CameraFilesDialog(QDialog):
    save_requested = Signal(object)

    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Записи двух камер"))
        self.resize(880, 580)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.original = deepcopy(project or {})
        self.worker, self.pending = None, {}
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(self.original.get("name", str(tr("Две камеры"))))
        form.addRow(tr("Название сессии"), self.name)
        layout.addLayout(form)
        columns = QHBoxLayout()
        self.lists, self.continuous = [], []
        for camera in range(2):
            column = QVBoxLayout()
            column.addWidget(QLabel(tr("Камера {v0}").format(v0=camera + 1)))
            files = QListWidget()
            files.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
            files.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
            self.lists.append(files)
            column.addWidget(files)
            row = QHBoxLayout()
            add, remove = QPushButton(tr("Добавить файлы…")), QPushButton(tr("Убрать выбранные"))
            add.clicked.connect(lambda checked=False, index=camera: self.add_files(index))
            remove.clicked.connect(lambda checked=False, index=camera: self.remove_files(index))
            row.addWidget(add)
            row.addWidget(remove)
            column.addLayout(row)
            continuous = QCheckBox(tr("Последовательные части без остановки камеры"))
            continuous.setChecked(self.original.get("tracks", [{}, {}])[camera].get("continuous", True))
            self.continuous.append(continuous)
            column.addWidget(continuous)
            columns.addLayout(column, 1)
        layout.addLayout(columns)
        for camera, track in enumerate(self.original.get("tracks", [])):
            self.apply_items(camera, track["parts"])
        hint = QLabel(tr("Перетащите файлы, чтобы изменить порядок. Для отдельных записей с паузами отключите последовательные части."))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.auto = QCheckBox(tr("Рассчитать сдвиг камер по времени съёмки"))
        self.auto.setChecked(not bool(project))
        layout.addWidget(self.auto)
        self.offset = QLineEdit(clock_text(self.original.get("offset", [0, 1]), True))
        form = QFormLayout()
        form.addRow(tr("Камера 2 начинается позже на"), self.offset)
        layout.addLayout(form)
        self.auto.toggled.connect(lambda checked: self.offset.setEnabled(not checked))
        self.offset.setEnabled(not self.auto.isChecked())
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setText(tr("Открыть сессию"))
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("Отмена"))
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(50)

    def apply_items(self, camera, values):
        self.lists[camera].clear()
        for value in values:
            item = QListWidgetItem(f"{Path(value['path']).name} · {clock_text(value['duration'])}")
            item.setData(Qt.ItemDataRole.UserRole, value)
            item.setToolTip(value["path"])
            self.lists[camera].addItem(item)

    def items(self, camera):
        return [self.lists[camera].item(index).data(Qt.ItemDataRole.UserRole) for index in range(self.lists[camera].count())]

    def remove_files(self, camera):
        if self.pending:
            return
        for item in self.lists[camera].selectedItems():
            self.lists[camera].takeItem(self.lists[camera].row(item))

    def add_files(self, camera):
        paths, _ = QFileDialog.getOpenFileNames(self, tr("Выберите части записи камеры"), "",
            tr("Видео (*.mp4 *.mov *.mts *.m2ts *.ts *.mkv *.avi *.webm *.m4v);;Все файлы (*)"))
        if not paths:
            return
        try:
            if self.worker is None or self.worker.reported_dead:
                if self.worker:
                    self.worker.close()
                self.worker = WorkerService(multicam_probe_main)
            token = uuid4().hex
            self.pending[token] = camera
            self.worker.request({"op": "probe", "token": token,
                                 "paths": [item["path"] for item in self.items(camera)] + paths})
            self.status.setText(tr("Читаем время съёмки и длительность частей…"))
            self.buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(False)
        except (RuntimeError, OSError) as error:
            self.status.setText(str(error))

    def poll(self):
        if not self.worker:
            return
        for event in self.worker.poll():
            if event["kind"] == "worker_error":
                self.pending.clear()
                self.status.setText(event["message"])
                continue
            camera = self.pending.pop(event.get("token"), None)
            if camera is None:
                continue
            if event["kind"] == "camera_files":
                self.apply_items(camera, event["items"])
                missing = any(item.get("recorded_at") is None for item in event["items"])
                self.status.setText(tr("Время съёмки не найдено. Совместите камеры вручную по одному моменту.") if missing
                                    else tr("Файлы готовы. Порядок частей можно изменить перетаскиванием."))
            else:
                self.status.setText(event["message"])
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(not self.pending)

    def save(self):
        if self.pending:
            return
        try:
            tracks = [track_from_recordings(self.items(index), self.continuous[index].isChecked()) for index in range(2)]
            value = {**self.original, "name": self.name.text(), "tracks": tracks,
                     "offset": automatic_offset(tracks) if self.auto.isChecked() else [parse_clock(self.offset.text()).numerator, parse_clock(self.offset.text()).denominator]}
            value.pop("cuts", None)
            value = validate_project(value)
            self.save_requested.emit(value)
            self.accept()
        except (ValueError, OSError) as error:
            self.status.setText(str(error))

    def done(self, result):
        self.timer.stop()
        if self.worker:
            self.worker.close()
            self.worker = None
        super().done(result)


class CameraAlignmentDialog(QDialog):
    aligned = Signal(object)

    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.controller, self.applied = controller, False
        self.setWindowTitle(tr("Совместить камеры"))
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(650, 260)
        layout = QVBoxLayout(self)
        hint = QLabel(tr("Найдите один и тот же момент на обеих камерах. Можно задать время или шагать по кадрам. Затем нажмите «Совместить текущие кадры»."))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        controller.begin_alignment()
        self.fields, self.actual = [], []
        for camera in range(2):
            row = QHBoxLayout()
            row.addWidget(QLabel(tr("Камера {v0}").format(v0=camera + 1)))
            field = QLineEdit(clock_text(controller.elapsed(camera) or 0, True))
            self.fields.append(field)
            row.addWidget(field)
            show = QPushButton(tr("Показать"))
            show.clicked.connect(lambda checked=False, index=camera: self.preview(index))
            row.addWidget(show)
            for delta, label in ((-1, "◀"), (1, "▶")):
                button = QPushButton(label)
                button.setToolTip(tr("Шаг по кадрам"))
                button.clicked.connect(lambda checked=False, index=camera, step=delta: controller.step_preview(index, step))
                row.addWidget(button)
            actual = QLabel()
            actual.setMinimumWidth(120)
            self.actual.append(actual)
            row.addWidget(actual)
            layout.addLayout(row)
        self.status = QLabel()
        layout.addWidget(self.status)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setText(tr("Совместить текущие кадры"))
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("Отмена"))
        self.buttons.accepted.connect(self.align)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(50)

    def preview(self, camera):
        try:
            self.controller.preview(camera, parse_clock(self.fields[camera].text()))
            if self.controller._preview[camera] is None:
                self.status.setText(tr("На этом месте у камеры нет записи"))
        except ValueError as error:
            self.status.setText(str(error))

    def refresh(self):
        for camera, label in enumerate(self.actual):
            at = self.controller.elapsed(camera)
            label.setText(clock_text(at, True) if at is not None else "—")
        ready = all(self.controller.present) and not any(self.controller._needs_seek) and all(c.can_control and c.state.phase != Phase.SEEKING for c in self.controller.controllers)
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(ready)

    def align(self):
        value = self.controller.align_current()
        if value is not None:
            self.applied = True
            self.aligned.emit(value)
            self.accept()

    def done(self, result):
        self.timer.stop()
        if not self.applied:
            self.controller.cancel_alignment()
        super().done(result)
