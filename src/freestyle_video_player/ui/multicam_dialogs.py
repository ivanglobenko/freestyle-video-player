"""Camera parts and independent matching-frame previews."""

from copy import deepcopy
from pathlib import Path
from time import monotonic
from uuid import uuid4

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QAbstractItemView, QFileDialog, QHBoxLayout, QListWidget, QListWidgetItem, QSlider, QVBoxLayout

from freestyle_video_player.application.i18n import tr
from freestyle_video_player.application.player import Phase
from freestyle_video_player.application.worker_service import WorkerService
from freestyle_video_player.domain.multicam import (automatic_offset, clock_text, parse_clock,
    seconds, track_from_recordings, validate_project)
from freestyle_video_player.ui.localized_widgets import (QCheckBox, QDialog, QDialogButtonBox,
    QFormLayout, QLabel, QLineEdit, QPushButton)
from freestyle_video_player.workers.multicam import multicam_probe_main
from freestyle_video_player.workers.playlist import natural_name


class CameraFilesDialog(QDialog):
    save_requested = Signal(object)

    def __init__(self, project, parent=None, add_camera=False):
        super().__init__(parent)
        self.setWindowTitle(tr("Добавить камеру") if add_camera else tr("Файлы камер"))
        self.resize(880, 580)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.original = deepcopy(project or {})
        self.worker, self.pending = None, {}
        self.last_activity, self.reading = monotonic(), {}
        layout = QVBoxLayout(self)
        form = QFormLayout()
        tracks = self.original.get("tracks", [])
        self.name = QLineEdit(self.original.get("name", str(tr("Две камеры"))))
        form.addRow(tr("Название сессии"), self.name)
        layout.addLayout(form)
        columns = QHBoxLayout()
        self.lists, self.continuous = [], []
        self.values, self.serial = {}, 0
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
            retry = QPushButton(tr("Повторить чтение"))
            add.clicked.connect(lambda checked=False, index=camera: self.add_files(index))
            remove.clicked.connect(lambda checked=False, index=camera: self.remove_files(index))
            retry.clicked.connect(lambda checked=False, index=camera: self.retry_files(index))
            row.addWidget(add)
            row.addWidget(remove)
            row.addWidget(retry)
            column.addLayout(row)
            continuous = QCheckBox(tr("Последовательные части без остановки камеры"))
            continuous.setChecked((tracks[camera] if camera < len(tracks) else {}).get("continuous", True))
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
        self.auto.setChecked(not bool(project) or len(tracks) < 2)
        layout.addWidget(self.auto)
        self.offset = QLineEdit(clock_text(self.original.get("offset", [0, 1]), True))
        form = QFormLayout()
        form.addRow(tr("Камера 2 начинается позже на"), self.offset)
        layout.addLayout(form)
        self.auto.toggled.connect(lambda checked: self.offset.setEnabled(not checked))
        self.offset.setEnabled(not self.auto.isChecked())
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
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
        self.refresh_status()

    def apply_items(self, camera, values):
        rows = []
        for value in values:
            value = dict(value)
            try:
                detail = (tr("Чтение…") if value.get("_pending") else tr("Ошибка чтения") if value.get("_error")
                          else clock_text(value["duration"]))
            except (KeyError, ValueError, ZeroDivisionError, TypeError) as error:
                value.update(_pending=False, _error=str(tr("Не удалось определить длительность части записи")) + f": {error}")
                detail = tr("Ошибка чтения")
            item = QListWidgetItem(f"{Path(value['path']).name} · {detail}")
            # Keep the values in Python: Qt cannot hold Windows file ids,
            # nanosecond times and other ints beyond its own integer types.
            self.serial += 1
            self.values[self.serial] = value
            item.setData(Qt.ItemDataRole.UserRole, str(self.serial))
            item.setToolTip(value["path"] + ("\n" + value["_error"] if value.get("_error") else ""))
            rows.append(item)
        for key in self.keys(camera):
            self.values.pop(key, None)
        self.lists[camera].clear()
        for item in rows:
            self.lists[camera].addItem(item)

    def keys(self, camera):
        return [int(self.lists[camera].item(index).data(Qt.ItemDataRole.UserRole))
                for index in range(self.lists[camera].count())]

    def items(self, camera):
        return [self.values[key] for key in self.keys(camera)]

    def remove_files(self, camera):
        if self.pending:
            return
        for item in self.lists[camera].selectedItems():
            self.lists[camera].takeItem(self.lists[camera].row(item))
        self.refresh_status()

    def add_files(self, camera):
        paths, _ = QFileDialog.getOpenFileNames(self, tr("Выберите части записи камеры"), "",
            tr("Видео (*.mp4 *.mov *.mts *.m2ts *.ts *.mkv *.avi *.webm *.m4v);;Все файлы (*)"))
        if not paths:
            return
        self.add_paths(camera, paths)

    def add_paths(self, camera, paths):
        values = self.items(camera)
        known = {Path(value["path"]) for value in values}
        for path in paths:
            path = Path(path).absolute()
            if path not in known:
                values.append({"path": str(path), "_pending": True})
                known.add(path)
        if not 1 <= len(values) <= 1000:
            self.status.setText(tr("Добавьте от 1 до 1000 частей для каждой камеры"))
            return
        # Show the selected names before starting native media reads. Failed
        # reads keep these rows and their original paths available for retry.
        self.apply_items(camera, values)
        self.read_files(camera)

    def retry_files(self, camera):
        if self.items(camera) and not any(value[0] == camera for value in self.pending.values()):
            self.read_files(camera)

    def read_files(self, camera):
        paths = [item["path"] for item in self.items(camera)]
        self.apply_items(camera, [{**item, "_pending": True, "_error": None} for item in self.items(camera)])
        token = uuid4().hex
        try:
            if self.worker is None or self.worker.reported_dead:
                if self.worker:
                    self.worker.close()
                self.worker = WorkerService(multicam_probe_main)
            self.pending[token] = (camera, paths)
            self.worker.request({"op": "probe", "token": token, "paths": paths})
            self.last_activity = monotonic()
        except (RuntimeError, OSError) as error:
            self.pending.pop(token, None)
            self.apply_failure(camera, paths, str(error))
        self.refresh_status()

    def apply_failure(self, camera, paths, message):
        selected = set(paths)
        self.apply_items(camera, [{**item, "_pending": False, "_error": message} if item["path"] in selected else item
                                  for item in self.items(camera)])

    def ready(self):
        # Camera 2 is optional: a session may hold a single recording.
        return (not self.pending and bool(self.items(0))
                and all(item.get("duration") and not item.get("_pending") and not item.get("_error")
                        for camera in range(2) for item in self.items(camera)))

    def refresh_status(self):
        errors = [tr("Камера {v0}: не удалось прочитать «{v1}»: {v2}").format(
            v0=camera + 1, v1=Path(item["path"]).name, v2=item["_error"])
            for camera in range(2) for item in self.items(camera) if item.get("_error")]
        if self.pending:
            for camera in range(2):
                if camera in self.reading:
                    progress = self.reading[camera]
                    errors.append(tr("Камера {v0}: читаем «{v1}» ({v2}/{v3})").format(
                        v0=camera + 1, v1=Path(progress["path"]).name, v2=progress["index"], v3=progress["count"]))
            if not self.reading:
                errors.append(tr("Читаем время съёмки и длительность частей…"))
        if errors:
            self.status.setText("\n".join(map(str, errors)))
        elif self.ready():
            missing = bool(self.items(1)) and any(item.get("recorded_at") is None for camera in range(2) for item in self.items(camera))
            self.status.setText(tr("Время съёмки не найдено. Совместите камеры вручную по одному моменту.") if missing
                                else tr("Файлы готовы. Порядок частей можно изменить перетаскиванием."))
        else:
            self.status.setText(tr("Добавьте хотя бы один файл для камеры 1"))
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(self.ready())
        for camera, files in enumerate(self.lists):
            files.setDragDropMode(QAbstractItemView.DragDropMode.NoDragDrop if any(
                request[0] == camera for request in self.pending.values()) else QAbstractItemView.DragDropMode.InternalMove)

    def poll(self):
        if not self.worker:
            return
        events = self.worker.poll()
        if events:
            self.last_activity = monotonic()
        elif self.pending and monotonic() - self.last_activity >= 60:
            # Covers a live child that never starts the request as well as a
            # native file open/seek that never returns. Keep the chosen paths.
            message = str(tr("Обработчик чтения не ответил за 60 секунд. Нажмите «Повторить чтение» или выберите другой файл."))
            self.worker.close()
            self.worker = None
            for camera, paths in self.pending.values():
                self.apply_failure(camera, paths, message)
            self.pending.clear()
            self.reading.clear()
            self.refresh_status()
            return
        for event in events:
            if event["kind"] == "worker_error":
                for camera, paths in self.pending.values():
                    self.apply_failure(camera, paths, event["message"])
                self.pending.clear()
                self.reading.clear()
                continue
            request = self.pending.get(event.get("token"))
            if request is None:
                continue
            camera, paths = request
            if event["kind"] == "camera_probe_started":
                self.reading[camera] = event
                continue
            self.pending.pop(event["token"])
            self.reading.pop(camera, None)
            try:
                self.apply_result(camera, paths, event)
            except Exception as error:  # never leave the rows "Reading…" for good
                self.apply_failure(camera, paths, f"{type(error).__name__}: {error}")
        if events:
            self.refresh_status()

    def apply_result(self, camera, paths, event):
        if event["kind"] == "camera_files":
            results = {Path(item["path"]): item for item in event["items"]}
            errors = {Path(item["path"]): item["message"] for item in event.get("errors", [])}
            requested = {Path(path) for path in paths}
            values = [results.get(Path(item["path"]), {**item, "_pending": False,
                      "_error": errors.get(Path(item["path"])) or str(tr("Не удалось определить длительность части записи"))})
                      if Path(item["path"]) in requested else item for item in self.items(camera)]
            if not any(value.get("_pending") for value in values):
                dated = all(value.get("recorded_at") is not None for value in values)
                values.sort(key=lambda value: ((value["recorded_at"], natural_name(Path(value["path"]).name)) if dated
                                              else natural_name(Path(value["path"]).name)))
            self.apply_items(camera, values)
        else:
            self.apply_failure(camera, paths, event["message"])

    def save(self):
        if not self.ready():
            self.refresh_status()
            return
        try:
            tracks = [track_from_recordings([{key: value for key, value in item.items() if not key.startswith("_")}
                      for item in self.items(index)], self.continuous[index].isChecked()) for index in range(2) if self.items(index)]
            value = {**self.original, "name": self.name.text(), "tracks": tracks,
                     "offset": automatic_offset(tracks) if self.auto.isChecked() else [parse_clock(self.offset.text()).numerator, parse_clock(self.offset.text()).denominator]}
            value.pop("cuts", None)
            if len(tracks) == 2 and len(self.original.get("tracks", [])) < 2:
                value["secondary_visible"] = True  # Show the camera that was just added.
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
        self.resize(900, 430)
        self.setModal(False)
        layout = QVBoxLayout(self)
        hint = QLabel(tr("Найдите один и тот же момент на обеих камерах. Можно задать время или шагать по кадрам. Затем нажмите «Совместить текущие кадры»."))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        controller.begin_alignment()
        self.fields, self.actual, self.sliders, self.limits = [], [], [], []
        self.seek_timer = QTimer(self)
        self.seek_timer.setSingleShot(True)
        self.seek_timer.setInterval(120)
        self.seek_timer.timeout.connect(self.flush_scrubs)
        self._scrubs = {}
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
            navigation = QHBoxLayout()
            for delta, text in ((-60, "−1 мин"), (-10, "−10 с"), (-1, "−1 с"),
                                (1, "+1 с"), (10, "+10 с"), (60, "+1 мин")):
                button = QPushButton(tr(text))
                button.clicked.connect(lambda checked=False, index=camera, step=delta: self.jump(index, step))
                navigation.addWidget(button)
            slider = QSlider(Qt.Orientation.Horizontal)
            end = controller.project['tracks'][camera]['parts'][-1]
            duration = float(seconds(end['start']) + seconds(end['duration']))
            self.limits.append(duration)
            slider.setRange(0, max(0, round(duration * 1000) - 1))
            slider.setPageStep(60000)
            slider.setSingleStep(1000)
            slider.setAccessibleName(tr('Шкала совмещения камеры {v0}').format(v0=camera + 1))
            slider.valueChanged.connect(lambda value, index=camera: self.scrub(index, value))
            slider.sliderReleased.connect(self.flush_scrubs)
            self.sliders.append(slider)
            navigation.addWidget(slider, 1)
            navigation.addWidget(QLabel(clock_text(duration)))
            layout.addLayout(navigation)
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
            self._scrubs.pop(camera, None)
            self.controller.preview(camera, parse_clock(self.fields[camera].text()))
            if self.controller._preview[camera] is None:
                self.status.setText(tr("На этом месте у камеры нет записи"))
        except ValueError as error:
            self.status.setText(str(error))

    def scrub(self, camera, value):
        self.fields[camera].setText(clock_text(value / 1000, True))
        self._scrubs[camera] = value / 1000
        self.seek_timer.start()

    def flush_scrubs(self):
        self.seek_timer.stop()
        pending, self._scrubs = self._scrubs, {}
        for camera, elapsed in pending.items():
            self.controller.preview(camera, elapsed)
        if any(self.controller._preview[camera] is None for camera in pending):
            self.status.setText(tr('На этом месте у камеры нет записи'))
        else:
            self.status.clear()

    def jump(self, camera, delta):
        current = self._scrubs.get(camera, self.controller.elapsed(camera) or 0)
        target = min(self.sliders[camera].maximum() / 1000, max(0., float(current) + delta))
        self.sliders[camera].setValue(round(target * 1000))
        self.flush_scrubs()

    def refresh(self):
        for camera, label in enumerate(self.actual):
            at = self.controller.elapsed(camera)
            label.setText(clock_text(at, True) if at is not None else "—")
            player = self.controller.controllers[camera]
            settled = player.can_control and player.state.phase != Phase.SEEKING and not self.controller._needs_seek[camera]
            if settled and at is not None and camera not in self._scrubs and not self.sliders[camera].isSliderDown():
                self.sliders[camera].blockSignals(True)
                self.sliders[camera].setValue(round(float(at) * 1000))
                self.sliders[camera].blockSignals(False)
                if not self.fields[camera].hasFocus():
                    self.fields[camera].setText(clock_text(at, True))
        ready = not self._scrubs and all(self.controller.present) and not any(self.controller._needs_seek) and all(c.can_control and c.state.phase != Phase.SEEKING for c in self.controller.controllers)
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(ready)

    def align(self):
        if self._scrubs:
            self.flush_scrubs()
            return
        value = self.controller.align_current()
        if value is not None:
            self.applied = True
            self.aligned.emit(value)
            self.accept()

    def done(self, result):
        self.timer.stop()
        self.seek_timer.stop()
        self._scrubs.clear()
        if not self.applied:
            self.controller.cancel_alignment()
        super().done(result)
