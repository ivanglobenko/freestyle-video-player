"""Clip cards, frame-boundary editing and asynchronous image loading."""

from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import Qt, QSize, Signal, QObject
from PySide6.QtGui import QImage, QPixmap, QIcon
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPushButton, QVBoxLayout, QWidget,
)


def timestamp(value):
    milliseconds = max(0, round(Fraction(value) * 1000))
    seconds, ms = divmod(milliseconds, 1000)
    hours, remainder = divmod(seconds, 3600)
    minutes, second = divmod(remainder, 60)
    return (f"{hours}:{minutes:02d}:{second:02d}" if hours else f"{minutes:02d}:{second:02d}") + f".{ms:03d}"


def clip_text(clip, metadata):
    bounds = clip["bounds"]
    observed = clip["observed"]
    if bounds:
        start = bounds["start"]
        origin = Fraction(*(observed.get("origin") or (metadata or {}).get("container_start", [0, 1])))
        begin = Fraction(start["pts"] * start["time_base_num"], start["time_base_den"]) - origin
        end = Fraction(*bounds["end_time"]) - origin
        count = bounds["end_ordinal"] - start["display_ordinal"]
        subtitle = f"{count} кадров · {float(end - begin):.2f} с"
        if clip["precision"] == "provisional":
            subtitle += " · Проверить кадры"
    else:
        end = Fraction(*observed["out"])
        begin = Fraction(*observed["in"]) if observed["kind"] == "manual" else max(0, end - Fraction(*observed["duration"]))
        subtitle = "Границы уточняются"
    return f"{timestamp(begin)} → {timestamp(end)}\n{subtitle}"


class ImageLoader(QObject):
    loaded = Signal(object, object, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="fvp-images")
        self.closed = False

    def load(self, paths, tag):
        def read():
            images = []
            for value in paths:
                path = Path(value)
                if path.stat().st_size > 8 * 1024 * 1024:
                    raise ValueError("Изображение превью слишком велико")
                image = QImage.fromData(path.read_bytes())
                if image.isNull():
                    raise ValueError("Не удалось прочитать кадр")
                images.append(image)
            return images

        def finished(future):
            if self.closed:
                return
            try:
                images, error = future.result(), ""
            except Exception as problem:
                images, error = [], str(problem)
            try:
                self.loaded.emit(tag, images, error)
            except RuntimeError:
                pass

        self.executor.submit(read).add_done_callback(finished)

    def close(self):
        self.closed = True
        self.executor.shutdown(wait=False, cancel_futures=True)


class FrameView(QLabel):
    def __init__(self):
        super().__init__("Подготовка кадра…")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(250, 160)
        self.setStyleSheet("background:#090d12;border:1px solid #344456;border-radius:6px;")
        self.image = None

    def set_image(self, image):
        self.image = image
        self.refresh()

    def refresh(self):
        if self.image is not None:
            self.setPixmap(QPixmap.fromImage(self.image).scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                                              Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.refresh()


class ClipEditor(QDialog):
    save_requested = Signal(str, int, object)

    def __init__(self, clip, coordinator, loader, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Границы фрагмента")
        self.resize(1020, 570)
        self.setModal(True)
        self.clip = clip
        self.coordinator = coordinator
        self.loader = loader
        self.tag = uuid4().hex
        self.first = clip["bounds"]["start"]["display_ordinal"]
        self.last = clip["bounds"]["last"]["display_ordinal"]
        self.request_id = None
        self.requested_pair = None
        self.accepted_bounds = None
        self.images_ready = False
        self.saving = False
        self._save_request = None
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Начало и конец включают выбранные кадры"))
        frames = QHBoxLayout()
        self.views, self.labels, self.buttons = [], [], []
        for side, title in enumerate(("Начало", "Конец")):
            column = QVBoxLayout()
            column.addWidget(QLabel(title))
            view = FrameView()
            self.views.append(view)
            column.addWidget(view, 1)
            label = QLabel()
            self.labels.append(label)
            column.addWidget(label)
            row = QHBoxLayout()
            for delta, text in ((-1, "−1 кадр"), (1, "+1 кадр")):
                button = QPushButton(text)
                button.clicked.connect(lambda checked=False, which=side, shift=delta: self.step(which, shift))
                self.buttons.append(button)
                row.addWidget(button)
            column.addLayout(row)
            frames.addLayout(column, 1)
        layout.addLayout(frames, 1)
        self.message = QLabel("Подготовка кадров…")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.dialog_buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.dialog_buttons.accepted.connect(self.save)
        self.dialog_buttons.rejected.connect(self.reject)
        self.save_button = self.dialog_buttons.button(QDialogButtonBox.StandardButton.Save)
        self.save_button.setText("Сохранить границы")
        self.dialog_buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        self.save_button.setEnabled(False)
        layout.addWidget(self.dialog_buttons)
        self.loader.loaded.connect(self.image_loaded)
        self.request()

    def step(self, side, delta):
        if self.saving:
            return
        if side == 0:
            self.first = max(0, min(self.last, self.first + delta))
        else:
            limit = self.coordinator.metadata["frame_count"] - (1 if self.coordinator.metadata.get("complete") else 2)
            self.last = min(limit, max(self.first, self.last + delta))
        self.accepted_bounds = None
        self.images_ready = False
        self.save_button.setEnabled(False)
        self.request()

    def request(self):
        if self.request_id is not None or self.saving:
            return
        try:
            self.requested_pair = (self.first, self.last)
            self.request_id = self.coordinator.preview_range(self.first, self.last, self.clip["bounds"])
            self.message.setText("Подготовка кадров…")
        except (RuntimeError, ValueError) as error:
            self.message.setText(str(error))
        self.refresh_buttons()

    def refresh_buttons(self):
        count = (self.coordinator.metadata or {}).get("frame_count", 0)
        ready = not self.saving and self.coordinator.source_valid
        self.save_button.setEnabled(ready and self.images_ready and self.accepted_bounds is not None)
        self.buttons[0].setEnabled(ready and self.first > 0)
        self.buttons[1].setEnabled(ready and self.first < self.last)
        self.buttons[2].setEnabled(ready and self.last > self.first)
        maximum = count - (1 if (self.coordinator.metadata or {}).get("complete") else 2)
        self.buttons[3].setEnabled(ready and self.last < maximum)

    def consume(self, event):
        if event["kind"] == "index_progress":
            self.refresh_buttons()
        if event.get("request_id") != self.request_id or event["kind"] not in ("preview", "preview_error"):
            return
        self.request_id = None
        if (self.first, self.last) != self.requested_pair:
            self.request()
            return
        if event["kind"] == "preview_error":
            self.message.setText(event["message"])
            return
        self.accepted_bounds = event["bounds"]
        self.images_ready = False
        self.loader.load(event["paths"], ("editor", self.tag, self.first, self.last))

    def image_loaded(self, tag, images, error):
        if tag != ("editor", self.tag, self.first, self.last) or self.saving or not self.isVisible():
            return
        if error:
            self.message.setText(error)
            self.accepted_bounds = None
            return
        for view, image in zip(self.views, images):
            view.set_image(image)
        bounds = self.accepted_bounds
        if bounds is None:
            return
        origin = Fraction(*self.coordinator.metadata["container_start"])
        for field, label in zip(("start", "last"), self.labels):
            frame = bounds[field]
            time = Fraction(frame["pts"] * frame["time_base_num"], frame["time_base_den"]) - origin
            label.setText(f"Кадр {frame['display_ordinal']} · {timestamp(time)}")
        count = bounds["end_ordinal"] - bounds["start"]["display_ordinal"]
        self.images_ready = True
        self.message.setText(f"{count} кадров" + (" · В диапазоне есть повреждённые кадры" if bounds["precision"] == "provisional" else ""))
        self.save_button.setEnabled(self.coordinator.source_valid)
        self.refresh_buttons()

    def save(self):
        if self.accepted_bounds is not None and self.images_ready and self.coordinator.source_valid and not self.saving:
            self.saving = True
            self.save_button.setEnabled(False)
            self.dialog_buttons.button(QDialogButtonBox.StandardButton.Cancel).setEnabled(False)
            self.refresh_buttons()
            self.message.setText("Сохраняем границы…")
            self.save_requested.emit(self.clip["id"], self.clip["current_revision"], self.accepted_bounds)

    def save_failed(self, message):
        self.saving = False
        self.message.setText(message)
        self.dialog_buttons.button(QDialogButtonBox.StandardButton.Cancel).setEnabled(True)
        self.save_button.setEnabled(bool(self.accepted_bounds) and self.coordinator.source_valid)
        self.refresh_buttons()

    def reject(self):
        if not self.saving:
            super().reject()

    def closeEvent(self, event):
        if self.saving:
            event.ignore()
        else:
            super().closeEvent(event)


class ClipPanel(QWidget):
    edit_requested = Signal(object)
    undo_requested = Signal()
    relink_requested = Signal()
    backup_requested = Signal()
    page_requested = Signal(int)

    def __init__(self, loader, parent=None):
        super().__init__(parent)
        self.loader = loader
        self.snapshot = None
        self._signature = None
        self.items = {}
        layout = QVBoxLayout(self)
        self.summary = QLabel("Сохранённые фрагменты")
        layout.addWidget(self.summary)
        self.state = QLabel("Откройте запись для разметки")
        self.state.setWordWrap(True)
        self.state.setObjectName("muted")
        layout.addWidget(self.state)
        self.list = QListWidget()
        self.list.setIconSize(QSize(100, 64))
        self.list.setStyleSheet("QListWidget{background:#141a22;border:none;} QListWidget::item{padding:8px;border-bottom:1px solid #293544;} QListWidget::item:selected{background:#253b42;}")
        self.list.itemDoubleClicked.connect(lambda item: self.edit())
        self.list.currentItemChanged.connect(self.refresh_edit)
        layout.addWidget(self.list, 1)
        page_row = QHBoxLayout()
        self.previous = QPushButton("‹")
        self.next = QPushButton("›")
        self.page_label = QLabel("1 / 1")
        self.previous.clicked.connect(lambda: self.page_requested.emit(-1))
        self.next.clicked.connect(lambda: self.page_requested.emit(1))
        page_row.addWidget(self.previous)
        page_row.addWidget(self.page_label, 1, Qt.AlignmentFlag.AlignCenter)
        page_row.addWidget(self.next)
        layout.addLayout(page_row)
        self.edit_button = QPushButton("Уточнить границы…")
        self.edit_button.clicked.connect(self.edit)
        self.edit_button.setEnabled(False)
        layout.addWidget(self.edit_button)
        self.undo_button = QPushButton("Отменить последнее действие")
        self.undo_button.clicked.connect(self.undo_requested)
        self.undo_button.setEnabled(False)
        layout.addWidget(self.undo_button)
        self.relink_button = QPushButton("Найти исходник…")
        self.relink_button.clicked.connect(self.relink_requested)
        layout.addWidget(self.relink_button)
        self.backup_button = QPushButton("Резервная копия библиотеки")
        self.backup_button.clicked.connect(self.backup_requested)
        layout.addWidget(self.backup_button)
        self.loader.loaded.connect(self.image_loaded)

    def apply(self, snapshot):
        self.snapshot = snapshot
        clips = snapshot["clips"]
        signature = tuple((clip["id"], clip["current_revision"], clip["thumbnail_path"]) for clip in clips)
        self.summary.setText(f"Фрагменты · {snapshot['total_clips']}")
        self.page_label.setText(f"{snapshot['page'] + 1} / {snapshot['pages']}")
        self.previous.setEnabled(snapshot["page"] > 0)
        self.next.setEnabled(snapshot["page"] + 1 < snapshot["pages"])
        self.undo_button.setEnabled(snapshot["can_undo"])
        if signature == self._signature:
            self.refresh_edit()
            return
        self._signature = signature
        selected = self.list.currentItem().data(Qt.ItemDataRole.UserRole) if self.list.currentItem() else None
        self.list.clear()
        self.items.clear()
        for clip in clips:
            item = QListWidgetItem(clip_text(clip, snapshot.get("index")))
            item.setData(Qt.ItemDataRole.UserRole, clip["id"])
            item.setSizeHint(QSize(280, 86))
            self.list.addItem(item)
            self.items[clip["id"]] = (item, clip["current_revision"])
            if clip["id"] == selected:
                self.list.setCurrentItem(item)
            if clip["thumbnail_path"]:
                self.loader.load([clip["thumbnail_path"]], ("thumb", clip["id"], clip["current_revision"]))
        if self.list.currentItem() is None and self.list.count():
            self.list.setCurrentRow(0)
        self.refresh_edit()

    def selected(self):
        item = self.list.currentItem()
        if not item or not self.snapshot:
            return None
        return next((clip for clip in self.snapshot["clips"] if clip["id"] == item.data(Qt.ItemDataRole.UserRole)), None)

    def refresh_edit(self, *args):
        selected = self.selected()
        self.edit_button.setEnabled(bool(selected and selected["bounds"]))

    def edit(self):
        selected = self.selected()
        if selected and selected["bounds"]:
            self.edit_requested.emit(selected)

    def image_loaded(self, tag, images, error):
        if not tag or tag[0] != "thumb" or error:
            return
        _, clip_id, revision = tag
        row = self.items.get(clip_id)
        if row and row[1] == revision:
            row[0].setIcon(QIcon(QPixmap.fromImage(images[0])))
