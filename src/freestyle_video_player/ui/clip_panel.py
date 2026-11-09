"""Clip cards and asynchronous image loading."""

from freestyle_video_player.application.i18n import tr

from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

from PySide6.QtCore import Qt, QSize, Signal, QObject, QItemSelectionModel
from PySide6.QtGui import QImage, QPixmap, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPushButton, QVBoxLayout, QWidget,
)
from freestyle_video_player.domain.clips import observed_range

from freestyle_video_player.ui.localized_widgets import QLabel, QPushButton, QWidget


def timestamp(value):
    milliseconds = max(0, round(Fraction(value) * 1000))
    seconds, ms = divmod(milliseconds, 1000)
    hours, remainder = divmod(seconds, 3600)
    minutes, second = divmod(remainder, 60)
    return (f"{hours}:{minutes:02d}:{second:02d}" if hours else f"{minutes:02d}:{second:02d}") + f".{ms:03d}"


def duration_text(value):
    seconds = max(0, int(Fraction(value)))
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def clip_text(clip, metadata):
    bounds = clip["bounds"]
    observed = clip["observed"]
    if bounds:
        start = bounds["start"]
        origin = Fraction(*(observed.get("origin") or (metadata or {}).get("container_start", [0, 1])))
        begin = Fraction(start["pts"] * start["time_base_num"], start["time_base_den"]) - origin
        end = Fraction(*bounds["end_time"]) - origin
        count = bounds["end_ordinal"] - start["display_ordinal"]
        subtitle = tr('{v0} кадров · {v1:.2f} с').format(v0=count, v1=float(end - begin))
        if clip["precision"] == "provisional":
            subtitle += tr(" · Проверить кадры")
    else:
        begin, end = observed_range(observed)
        subtitle = tr('{v0:.2f} с').format(v0=float(end - begin))
    if not clip["thumbnail_path"]:
        subtitle += " · " + (tr("Миниатюра недоступна") if clip.get("thumbnail_error") else tr("Миниатюра готовится"))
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
                    raise ValueError(tr("Изображение превью слишком велико"))
                image = QImage.fromData(path.read_bytes())
                if image.isNull():
                    raise ValueError(tr("Не удалось прочитать кадр"))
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


class ClipPanel(QWidget):
    note_requested = Signal(object)
    undo_requested = Signal()
    relink_requested = Signal()
    backup_requested = Signal()
    page_requested = Signal(int)

    def __init__(self, loader, parent=None):
        super().__init__(parent)
        self.loader = loader
        self.snapshot = None
        self._signature = None
        self._media_message = None
        self._media_pause = ""
        self._media_rendered = None
        self.items = {}
        layout = QVBoxLayout(self)
        self.summary = QLabel(tr("Сохранённые фрагменты"))
        layout.addWidget(self.summary)
        self.state = QLabel(tr("Откройте запись для разметки"))
        self.state.setWordWrap(True)
        self.state.setObjectName("muted")
        layout.addWidget(self.state)
        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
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
        self.edit_button = QPushButton(tr("Заметка…"))
        self.edit_button.clicked.connect(self.edit)
        self.edit_button.setEnabled(False)
        layout.addWidget(self.edit_button)
        self.undo_button = QPushButton(tr("Отменить последнее действие"))
        self.undo_button.clicked.connect(self.undo_requested)
        self.undo_button.setEnabled(False)
        layout.addWidget(self.undo_button)
        self.relink_button = QPushButton(tr("Найти исходник…"))
        self.relink_button.clicked.connect(self.relink_requested)
        layout.addWidget(self.relink_button)
        self.backup_button = QPushButton(tr("Резервная копия библиотеки"))
        self.backup_button.clicked.connect(self.backup_requested)
        layout.addWidget(self.backup_button)
        self.loader.loaded.connect(self.image_loaded)

    def set_media_status(self, text, working=False):
        self._media_message = text if working else None
        self._media_rendered = text + (tr("\nПауза: ") + self._media_pause if working and self._media_pause else "")
        self.state.setText(self._media_rendered)

    def set_media_pause(self, reason):
        if reason == self._media_pause:
            return
        self._media_pause = reason
        if self._media_message and self.state.text() == self._media_rendered:
            self.set_media_status(self._media_message, working=True)

    def apply(self, snapshot):
        self.snapshot = snapshot
        clips = snapshot["clips"]
        signature = tuple((clip["id"], clip["current_revision"], clip["thumbnail_path"], clip.get("thumbnail_error"), (clip.get("note") or {}).get("revision"), (clip.get("note") or {}).get("stt_state"), (clip.get("note") or {}).get("capture_state")) for clip in clips)
        self.summary.setText(tr('Фрагменты · {v0}').format(v0=snapshot['total_clips']))
        self.page_label.setText(f"{snapshot['page'] + 1} / {snapshot['pages']}")
        self.previous.setEnabled(snapshot["page"] > 0)
        self.next.setEnabled(snapshot["page"] + 1 < snapshot["pages"])
        self.undo_button.setEnabled(snapshot["can_undo"])
        if signature == self._signature:
            self.refresh_edit()
            return
        self._signature = signature
        selected = set(self.selected_ids())
        self.list.clear()
        self.items.clear()
        for clip in clips:
            text = clip_text(clip, snapshot.get("index"))
            if clip.get("note"):
                note = clip["note"]
                caption = {"recording": tr("Запись голоса…"), "ready": tr("Аудиозаметка"), "partial": tr("Неполная аудиозаметка"), "error": tr("Микрофон недоступен · добавить текст")}.get(note["capture_state"], tr("Текстовая заметка"))
                text += "\n" + ((note["edited_text"] or caption)[:70])
            item = QListWidgetItem(text)
            item.setToolTip(clip.get("thumbnail_error") or tr("Временные отметки фрагмента сохранены. Миниатюра берётся около его начала."))
            item.setData(Qt.ItemDataRole.UserRole, clip["id"])
            item.setSizeHint(QSize(280, 86))
            self.list.addItem(item)
            self.items[clip["id"]] = (item, clip["current_revision"])
            if clip["id"] in selected:
                item.setSelected(True)
            if clip["thumbnail_path"]:
                self.loader.load([clip["thumbnail_path"]], ("thumb", clip["id"], clip["current_revision"]))
        if not self.list.selectedItems() and self.list.count():
            self.list.setCurrentRow(0)
        elif self.list.selectedItems():
            self.list.setCurrentItem(self.list.selectedItems()[0], QItemSelectionModel.SelectionFlag.NoUpdate)
        self.refresh_edit()

    def selected(self):
        item = self.list.currentItem()
        if not item or not self.snapshot:
            return None
        return next((clip for clip in self.snapshot["clips"] if clip["id"] == item.data(Qt.ItemDataRole.UserRole)), None)

    def selected_ids(self):
        return [item.data(Qt.ItemDataRole.UserRole) for item in self.list.selectedItems()]

    def refresh_edit(self, *args):
        selected = self.selected()
        self.edit_button.setEnabled(bool(selected))

    def edit(self):
        selected = self.selected()
        if selected:
            self.note_requested.emit(selected)

    def image_loaded(self, tag, images, error):
        if not tag or tag[0] != "thumb" or error:
            return
        _, clip_id, revision = tag
        row = self.items.get(clip_id)
        if row and row[1] == revision:
            row[0].setIcon(QIcon(QPixmap.fromImage(images[0])))
