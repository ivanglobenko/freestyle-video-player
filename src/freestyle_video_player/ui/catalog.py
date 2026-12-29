"""Файл → Каталог тренировок…: every training and fragment without opening the recordings."""

from collections import deque
import time

from PySide6.QtCore import QEvent, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QHBoxLayout, QInputDialog, QTreeWidget, QTreeWidgetItem, QVBoxLayout

from freestyle_video_player.application.i18n import tr
from freestyle_video_player.domain.catalog import group_cards
from freestyle_video_player.ui import theme
from freestyle_video_player.ui.localized_widgets import QComboBox, QDialog, QLabel, QLineEdit, QPushButton

CARD = Qt.ItemDataRole.UserRole
THUMB = QSize(112, 63)
LOADING = 6  # thumbnails read at once


def time_text(value):
    total = max(0, int(value))
    hours, rest = divmod(total, 3600)
    return f"{hours:02d}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60:02d}:{rest % 60:02d}"


def card_lines(card, default_athlete=""):
    """(kayaker — trick, time · grade · availability) of one fragment card."""
    athlete = card.get("athlete") or default_athlete
    trick = card.get("trick") or str(tr("Без трюка"))
    first = " — ".join(value for value in (athlete, trick) if value)
    second = [time_text(card["begin"])]
    grade = {"good": tr("Удачно"), "bad": tr("Неудачно")}.get(card.get("rating"))
    if grade:
        second.append(str(grade))
    if not card.get("available"):
        second.append(str(tr("Исходник недоступен")))
    return first, " · ".join(second)


class CatalogDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(tr("Каталог тренировок"))
        self.resize(760, 640)
        self.catalog, self.request, self.saving, self.loaded_at = None, None, None, 0.
        self.icons, self.queue, self.loading, self.values = {}, deque(), set(), []
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Поиск: каякер, трюк, текст заметки, спот"))
        self.search.setClearButtonEnabled(True)
        # Typing waits for a pause: a large library is regrouped once, not per key.
        self.search_timer = QTimer(self, singleShot=True, interval=250)
        self.search_timer.timeout.connect(self.fill)
        self.search.textChanged.connect(lambda: self.search_timer.start())
        row.addWidget(self.search, 1)
        self.grouping = QComboBox()
        for title, value in ((tr("По тренировкам"), "training"), (tr("По датам"), "date"), (tr("По спотам"), "spot")):
            self.grouping.addItem(title, value)
        self.grouping.currentIndexChanged.connect(self.fill)
        row.addWidget(self.grouping)
        layout.addLayout(row)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIconSize(THUMB)
        self.tree.setUniformRowHeights(False)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.itemActivated.connect(self.open_item)
        self.tree.currentItemChanged.connect(lambda *args: self.update_buttons())
        layout.addWidget(self.tree, 1)
        self.status = QLabel(tr("Загружаем каталог…"))
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        self.details = QPushButton(tr("Название и спот…"))
        self.details.clicked.connect(self.edit_details)
        self.open_button = QPushButton(tr("Открыть"))
        self.open_button.clicked.connect(lambda: self.open_item(self.tree.currentItem()))
        close = QPushButton(tr("Закрыть"))
        close.clicked.connect(self.close)
        buttons.addWidget(self.details)
        buttons.addStretch()
        buttons.addWidget(self.open_button)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        window.image_loader.loaded.connect(self.image_loaded)
        self.finished.connect(lambda result: self.disconnect_loader())
        self.update_buttons()
        self.refresh()

    def disconnect_loader(self):
        try:
            self.window.image_loader.loaded.disconnect(self.image_loaded)
        except (RuntimeError, TypeError):
            pass

    def changeEvent(self, event):
        # Back from the review area: fragments or notes may have changed.
        if (event.type() == QEvent.Type.ActivationChange and self.isActiveWindow() and self.catalog is not None
                and self.request is None and self.saving is None and time.monotonic() - self.loaded_at > 1):
            self.refresh()
        super().changeEvent(event)

    def refresh(self):
        self.loaded_at = time.monotonic()
        try:
            self.request = self.window.clip_feature.external("library_catalog")
        except (RuntimeError, AttributeError) as error:
            self.status.setText(str(error))

    def consume(self, event):
        if event.get("kind") != "repository" or event.get("id") not in (self.request, self.saving):
            return False
        saving = event["id"] == self.saving
        if saving:
            self.saving = None
        else:
            self.request = None
        if "error" in event:
            self.status.setText(tr("Каталог не загружен: {v0}").format(v0=event["error"]) if not saving else
                                tr("Не сохранено: {v0}").format(v0=event["error"]))
            return True
        if saving:
            self.window.training_details_saved(event["result"])
            self.apply(event["result"]["catalog"])
        else:
            self.apply(event["result"])
        return True

    def apply(self, catalog):
        self.catalog = catalog
        self.fill()

    def value(self, item):
        """Qt items keep only an index; converting a dict per item is slow for big libraries."""
        index = item.data(0, CARD) if item else None
        return self.values[index] if index is not None else None

    def keep(self, item, value):
        item.setData(0, CARD, len(self.values))
        self.values.append(value)

    def selected(self):
        return self.value(self.tree.currentItem())

    def fill(self):
        if self.catalog is None:
            return
        current = self.selected()
        current_key = (current or {}).get("clip_id") or (current or {}).get("training_id")
        groups = group_cards(self.catalog, self.grouping.currentData(), self.search.text())
        settings = getattr(self.window.voice, "note_settings", None) or {}
        default = settings.get("default_athlete", "")
        trainings = {training["id"]: training for training in self.catalog["trainings"]}
        self.search_timer.stop()
        self.tree.setUpdatesEnabled(False)
        self.tree.clear()
        self.values = []
        self.queue.clear()
        bold = QFont(self.tree.font())
        bold.setBold(True)
        restore = None
        for group in groups:
            header = QTreeWidgetItem([f'{group["title"]}  ({len(group["cards"])})'])
            header.setFont(0, bold)
            header.setFlags(header.flags() & ~Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
            training = group["training"]
            if training:
                self.keep(header, {"training_id": training["id"]})
                header.setFlags(header.flags() | Qt.ItemFlag.ItemIsSelectable)
                if not training["available"]:
                    header.setToolTip(0, tr("Часть файлов записи недоступна; фрагменты и заметки сохранены"))
                if current_key == training["id"]:
                    restore = header
            self.tree.addTopLevelItem(header)
            children = []
            for card in group["cards"]:
                first, second = card_lines(card, default)
                if group["training"] is None:
                    second = " · ".join((trainings[card["project_id"]]["name"], second))
                item = QTreeWidgetItem([f"{first}\n{second}"])
                self.keep(item, card)
                item.setSizeHint(0, QSize(THUMB.width(), THUMB.height() + 8))
                tip = [first, second]
                if card.get("text"):
                    tip.append(card["text"])
                item.setToolTip(0, "\n".join(tip))
                if not card.get("available"):
                    item.setForeground(0, QColor(theme.MUTED))
                self.set_icon(item, card)
                children.append(item)
                if current_key == card["clip_id"]:
                    restore = item
            header.addChildren(children)
            header.setExpanded(True)
        self.tree.setUpdatesEnabled(True)
        if restore:
            self.tree.setCurrentItem(restore)
        cards = len(self.catalog["cards"])
        shown = sum(len(group["cards"]) for group in groups)
        self.status.setText(tr("Фрагментов: {v0} из {v1}; тренировок: {v2}. Двойной щелчок открывает фрагмент.").format(
            v0=shown, v1=cards, v2=len(self.catalog["trainings"])) if cards else
            tr("Сохранённых фрагментов пока нет. Откройте запись и отметьте фрагмент."))
        self.update_buttons()
        self.load_next()

    def set_icon(self, item, card):
        key = card.get("thumbnail_path")
        if key and key in self.icons:
            item.setIcon(0, self.icons[key])
        elif key:
            self.queue.append(key)

    def load_next(self):
        while self.queue and len(self.loading) < LOADING:
            path = self.queue.popleft()
            if path not in self.icons and path not in self.loading:
                self.loading.add(path)
                self.window.image_loader.load([path], ("catalog", path))

    def image_loaded(self, tag, images, error):
        if not isinstance(tag, tuple) or tag[0] != "catalog" or tag[1] not in self.loading:
            return
        path = tag[1]
        self.loading.discard(path)
        if images and not error:
            icon = QIcon(QPixmap.fromImage(images[0].scaled(THUMB, Qt.AspectRatioMode.KeepAspectRatio,
                                                            Qt.TransformationMode.SmoothTransformation)))
            self.icons[path] = icon
            for index in range(self.tree.topLevelItemCount()):
                header = self.tree.topLevelItem(index)
                for child in range(header.childCount()):
                    item = header.child(child)
                    if self.value(item).get("thumbnail_path") == path:
                        item.setIcon(0, icon)
        self.load_next()

    def training_of(self, value):
        if not value or not self.catalog:
            return None
        key = value.get("training_id") or value.get("project_id")
        return next((training for training in self.catalog["trainings"] if training["id"] == key), None)

    def update_buttons(self):
        value = self.selected()
        training = self.training_of(value)
        self.details.setEnabled(bool(training) and not training.get("legacy") and self.saving is None)
        self.open_button.setEnabled(bool(value))

    def edit_details(self):
        training = self.training_of(self.selected())
        if not training or training.get("legacy"):
            return
        name, ok = QInputDialog.getText(self, tr("Название тренировки"), tr("Название"), text=training["name"])
        if not ok:
            return
        spots = sorted({item["spot"] for item in self.catalog["trainings"] if item.get("spot")}, key=str.casefold)
        current = training.get("spot", "")
        choices = [current] + [spot for spot in spots if spot != current] if current else [""] + spots
        spot, ok = QInputDialog.getItem(self, tr("Спот тренировки"), tr("Спот (место тренировки)"), choices, 0, True)
        if not ok:
            return
        try:
            self.saving = self.window.clip_feature.external("save_training_details", training["id"], name, spot)
            self.status.setText(tr("Сохраняем…"))
        except RuntimeError as error:
            self.status.setText(str(error))
        self.update_buttons()

    def open_item(self, item):
        value = self.value(item)
        if not value:
            return
        training = self.training_of(value)
        message = self.window.open_catalog_card(value, training)
        if message:
            self.status.setText(message)
        elif value.get("clip_id") and not value.get("available"):
            self.status.setText(tr("Исходник недоступен: открыта сессия с заметками и миниатюрами; укажите файл через «Найти исходник…»."))


class CatalogWindowMixin:
    """The main window's side: open the catalog, open a card in the review area."""

    def show_catalog(self):
        dialog = getattr(self, "_catalog_dialog", None)
        if dialog:
            dialog.refresh()
            dialog.raise_()
            dialog.activateWindow()
            return
        if not self.clip_feature or not self.clip_feature.ready:
            self.statusBar().showMessage(tr("Библиотека ещё открывается"))
            return
        dialog = self._catalog_dialog = CatalogDialog(self)
        dialog.destroyed.connect(lambda: setattr(self, "_catalog_dialog", None))
        dialog.show()

    def catalog_consume(self, event):
        dialog = getattr(self, "_catalog_dialog", None)
        return bool(dialog and dialog.consume(event))

    def open_catalog_card(self, value, training):
        """Open a training or one fragment of it; returns a message when it cannot open now."""
        review = getattr(self, "_multicam_window", None)
        if review is None:
            return str(tr("Область просмотра ещё не открыта"))
        return review.open_catalog_item(value, training)

    def training_details_saved(self, value):
        review = getattr(self, "_multicam_window", None)
        if review:
            review.training_details_saved(value)
