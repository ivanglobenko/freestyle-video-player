"""The note panel beside the video: the same in the window and in fullscreen.

It replaces the note dialog of the review window. Edits are saved on their
own (after a pause in typing, on a fragment change, on close) as drafts that
may lack required fields; export checks them as before.
"""

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, QStringListModel, Qt, QTimer, QUrl
from PySide6.QtWidgets import (QCompleter, QFrame, QHBoxLayout, QLayout, QMenu, QMessageBox, QScrollArea, QSizePolicy,
                               QVBoxLayout)

from freestyle_video_player.application.i18n import tr
from freestyle_video_player.domain.clips import rational
from freestyle_video_player.domain.multicam import clock_text, parse_clock, seconds
from freestyle_video_player.domain.notes import parse_note, validate_required_fields
from freestyle_video_player.ui import theme
from freestyle_video_player.ui.localized_widgets import QLabel, QLineEdit, QPlainTextEdit, QWidget
from freestyle_video_player.ui.review_widgets import ActionButton

FIELDS = ("athlete", "trick", "direction", "rating", "description")
AUTOSAVE_MS = 1200
NAME_CHIPS, TRICK_CHIPS = 8, 6  # chips on the panel and the after-clip card: the field covers the rest


class FlowLayout(QLayout):
    """Chips that wrap to the next line."""

    def __init__(self, parent=None, spacing=8):
        super().__init__(parent)
        self.items, self._spacing = [], spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self.items.append(item)

    def count(self):
        return len(self.items)

    def itemAt(self, index):
        return self.items[index] if 0 <= index < len(self.items) else None

    def takeAt(self, index):
        return self.items.pop(index) if 0 <= index < len(self.items) else None

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._arrange(QRect(0, 0, width, 0), False)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._arrange(rect, True)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for item in self.items:
            size = size.expandedTo(item.minimumSize())
        return size

    def _arrange(self, rect, apply):
        x, y, line = rect.x(), rect.y(), 0
        for item in self.items:
            if item.widget() and item.widget().isHidden():
                continue
            hint = item.sizeHint()
            if x + hint.width() > rect.right() + 1 and line:
                x, y, line = rect.x(), y + line + self._spacing, 0
            if apply:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self._spacing
            line = max(line, hint.height())
        return y + line - rect.y()


class Chip(ActionButton):
    def __init__(self, text, parent=None):
        super().__init__(text, parent=parent)
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # the typing field keeps the focus
        self.setFixedHeight(40)
        self.set_extra_style("QToolButton { padding: 0 12px; min-height: 0; }")

    def sizeHint(self):
        return QSize(max(40, super().sizeHint().width()), 40)


class NotePanel(QFrame):
    """Fields of the selected fragment's note; ``host`` is the review window."""

    def __init__(self, host):
        super().__init__(host)
        self.host, self.voice = host, host.owner.voice
        self.setObjectName("notePanel")
        self.setStyleSheet(f"QFrame#notePanel {{ background: {theme.PANEL}; border-left: 1px solid {theme.BORDER}; }}"
                           "QLabel#section { color: %s; }" % theme.MUTED)
        self.setFixedWidth(380)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        self.cut = self.note = None
        self.dirty = self.applying = False
        self.touched = set()
        self.serial = 0  # edits so far; a save is current when no edit followed it
        self.save_request = self.saving_serial = self.retime_request = None
        self.drafts = {}  # note id → (text, fields) refused by the library
        self.suggestions = {"athletes": [], "tricks": [], "dictionary": []}
        self.player = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.flush)
        self._build()
        self.hide()

    # Layout --------------------------------------------------------------

    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        head = QWidget()
        head_row = QHBoxLayout(head)
        head_row.setContentsMargins(20, 16, 16, 8)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.title = QLabel()
        self.title.setStyleSheet("font-size: 15px; font-weight: 700;")
        self.status = QLabel(tr("Сохраняется автоматически"))
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        self.unfilled = QLabel()
        self.unfilled.setStyleSheet(f"color: {theme.UNFILLED};")
        self.unfilled.setWordWrap(True)
        for label in (self.title, self.status, self.unfilled):
            titles.addWidget(label)
        head_row.addLayout(titles, 1)
        self.more = ActionButton("", "more")
        self.more.set_compact(True)
        self.more.setToolTip(tr("Ещё"))
        self.more.setFixedWidth(theme.BUTTON_HEIGHT)
        self.more.setPopupMode(ActionButton.ToolButtonPopupMode.InstantPopup)
        self.more_menu = QMenu(self)
        self.more_menu.aboutToShow.connect(self.fill_more_menu)
        self.more.setMenu(self.more_menu)
        self.close_button = ActionButton(tr("Закрыть заметку"), "close")
        self.close_button.set_compact(True)
        self.close_button.setFixedWidth(theme.BUTTON_HEIGHT)
        self.close_button.clicked.connect(self.close_panel)
        self.back_to_video = ActionButton(tr("К видео"))
        self.back_to_video.clicked.connect(self.close_panel)
        for widget in (self.more, self.close_button, self.back_to_video):
            head_row.addWidget(widget, 0, Qt.AlignmentFlag.AlignTop)
        outer.addWidget(head)

        body = QWidget()
        form = QVBoxLayout(body)
        form.setContentsMargins(20, 4, 20, 12)
        form.setSpacing(8)
        times = QHBoxLayout()
        self.begin, self.end = QLineEdit(), QLineEdit()
        for field, side in ((self.begin, "begin"), (self.end, "end")):
            field.setPlaceholderText("00:00:00.000")
            field.setToolTip(tr("Часы:минуты:секунды.миллисекунды; можно ввести только секунды"))
            field.setMinimumHeight(theme.BUTTON_HEIGHT)
            field.setMinimumWidth(0)
            field.editingFinished.connect(lambda which=side: self.retime_from_fields(which))
            times.addWidget(field)
        form.addLayout(times)
        self.athlete = QLineEdit()
        self.athlete_chips = QWidget()
        self.athlete_flow = FlowLayout(self.athlete_chips)
        self.trick = QLineEdit()
        self.trick_chips = QWidget()
        self.trick_flow = FlowLayout(self.trick_chips)
        self.completer = QCompleter(self)
        self.completer.setModel(QStringListModel([], self.completer))
        self.completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self.trick.setCompleter(self.completer)
        # Athletes of this library first, then popular names of the notes' language.
        self.athlete_completer = QCompleter(self)
        self.athlete_completer.setModel(QStringListModel([], self.athlete_completer))
        self.athlete_completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.athlete_completer.setFilterMode(Qt.MatchFlag.MatchStartsWith)
        self.athlete.setCompleter(self.athlete_completer)
        self.trick_label = self.section(tr("Трюк"))
        for widget in (self.section(tr("Каякер")), self.athlete, self.athlete_chips, self.trick_label, self.trick,
                       self.trick_chips):
            form.addWidget(widget)
        marks_box = QWidget()
        marks = FlowLayout(marks_box, spacing=12)
        self.direction_buttons, self.rating_buttons = {}, {}
        for title, values, store in ((tr("Сторона"), (("left", tr("Л"), tr("Левый")), ("right", tr("П"), tr("Правый"))),
                                      self.direction_buttons),
                                     (tr("Оценка"), (("good", tr("Удачно"), None), ("bad", tr("Неудачно"), None)),
                                      self.rating_buttons)):
            group = QWidget()
            column = QVBoxLayout(group)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(6)
            column.addWidget(self.section(title))
            row = QHBoxLayout()
            row.setSpacing(8)
            for value, label, hint in values:
                chip = Chip(label)
                if hint:
                    chip.setToolTip(hint)
                    chip.set_extra_style("QToolButton { padding: 0; min-height: 0; }")
                    chip.setFixedWidth(40)  # Л / П: square, so side and grade share a row
                chip.clicked.connect(lambda checked=False, group=store, key=value: self.pick(group, key))
                store[value] = chip
                row.addWidget(chip)
            column.addLayout(row)
            marks.addWidget(group)
        form.addWidget(marks_box)
        self.description_label = self.section(tr("Описание"))
        self.description = QPlainTextEdit()
        self.description.setFixedHeight(70)
        self.description.installEventFilter(self)
        form.addWidget(self.description_label)
        form.addWidget(self.description)
        self.text_label = self.section(tr("Текст заметки"))
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText(tr("Голосовая расшифровка или текстовая заметка"))
        self.text.setFixedHeight(70)
        self.text.installEventFilter(self)
        form.addWidget(self.text_label)
        form.addWidget(self.text)
        self.record = ActionButton(tr("Надиктовать"), "mic")
        self.record.set_icon_in_full(True)
        self.record.clicked.connect(self.host.record_selected)
        self.voice_stop = ActionButton(tr("Завершить запись"), "stop")
        self.voice_stop.clicked.connect(lambda: self.voice.stop())
        self.voice_cancel = ActionButton(tr("Отменить запись"), "cancel")
        self.voice_cancel.clicked.connect(lambda: self.voice.stop("cancel"))
        for button in (self.record, self.voice_stop, self.voice_cancel):
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            form.addWidget(button)
        self.voice_stop.hide()  # shown only while a voice note is being recorded
        self.voice_cancel.hide()
        form.addStretch(1)
        self.scroll = QScrollArea()
        self.scroll.setWidget(body)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        outer.addWidget(self.scroll, 1)

        foot = QWidget()
        foot.setObjectName("noteFoot")
        foot.setStyleSheet(f"QWidget#noteFoot {{ border-top: 1px solid {theme.BORDER}; }}")
        foot_row = QHBoxLayout(foot)
        foot_row.setContentsMargins(20, 12, 20, 12)
        self.previous = ActionButton(tr("Предыдущий фрагмент"), "back_arrow")
        self.previous.set_compact(True)
        self.previous.setFixedWidth(theme.BUTTON_HEIGHT)
        self.previous.clicked.connect(lambda: self.go(-1))
        self.next = ActionButton(tr("Следующий фрагмент"), key="Enter", primary=True)
        self.next.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.next.clicked.connect(lambda: self.go(1))
        foot_row.addWidget(self.previous)
        foot_row.addWidget(self.next, 1)
        outer.addWidget(foot)

        for field in (self.athlete, self.trick, self.begin, self.end):
            field.returnPressed.connect(self.enter)
        for widget in (self.athlete, self.trick, self.description, self.text):
            widget.textChanged.connect(lambda *args, source=widget: self.changed(source))
        self.athlete.textChanged.connect(self.refresh_chips)
        self.trick.textChanged.connect(self.refresh_chips)
        self.apply_policy()

    @staticmethod
    def section(text):
        label = QLabel(text)
        label.setObjectName("section")
        return label

    # Opening and switching ---------------------------------------------

    def open_for(self, cut):
        if not self.isVisible():
            self.show()
            self.voice_request_suggestions()
            if not self.dirty and self.save_request is None:
                self.cut = None  # read the note again: it may have changed while the panel was closed
        self.show_cut(cut)
        self.refresh_mode()

    def voice_request_suggestions(self):
        try:
            self.voice.suggestions()
        except (RuntimeError, ValueError):
            pass

    def show_cut(self, cut):
        """Show ``cut``'s note; the edits of the previous fragment are saved first."""
        if cut is None:
            return
        if self.cut and self.cut["id"] == cut["id"]:
            self.cut = cut
            self.show_times()
            note = cut["clip"].get("note")
            if note and self.note and note.get("id") == self.note["id"] and note["revision"] > self.note["revision"]:
                self.load(note)  # changed elsewhere, e.g. by «Отменить»
            return
        self.flush()
        self.cut, self.note = cut, None
        self.reset_fields()
        self.show_times()
        self.title.setText(self.counter())
        self.status.setText(tr("Загружаем заметку…"))
        self.setEnabled(True)
        self.request_note()
        note = cut["clip"].get("note")
        if note and note.get("id"):
            self.load(note)

    def request_note(self):
        """Read the note from the library; the answer arrives through ``load``."""
        try:
            self.voice.note_for_clip(self.cut["clip"]["id"])
        except (RuntimeError, ValueError) as error:
            self.status.setText(str(error))

    def quick(self, cut, field, value):
        """Set one field from the after-clip card; saved like any other edit."""
        self.show_cut(cut)
        self.applying = True
        self.set_value(field, value)
        self.applying = False
        self.mark(field)
        self.refresh_chips()

    def counter(self):
        cuts = self.host.cuts
        for row in range(cuts.count()):
            if self.host.cut_of(cuts.item(row))["id"] == self.cut["id"]:
                return str(tr("Фрагмент {v0} из {v1}").format(v0=row + 1, v1=cuts.count()))
        return str(tr("Фрагмент"))

    def reset_fields(self):
        self.applying = True
        for field in (self.athlete, self.trick, self.description, self.text):
            field.clear()
        for chip in list(self.direction_buttons.values()) + list(self.rating_buttons.values()):
            chip.setChecked(False)
            chip.refresh_icon()
        self.applying = False
        self.dirty, self.touched = False, set()

    def show_times(self):
        if self.cut:
            for field, key in ((self.begin, "begin"), (self.end, "end")):
                if not field.hasFocus():
                    field.setText(clock_text(self.cut[key], True))

    def load(self, note):
        """A note from the library: applied to fields the user has not changed since the last save."""
        if not self.cut or note["clip_id"] != self.cut["clip"]["id"]:
            return
        same = self.note is not None and self.note["id"] == note["id"]
        if same and note["revision"] < self.note["revision"]:
            return
        fresh = not same or note["revision"] > self.note["revision"]
        self.note = note
        fields = note.get("fields", {})
        values = {"text": note.get("edited_text", ""), **{name: fields.get(name, "") for name in FIELDS}}
        default = self.voice.note_settings["default_athlete"]
        if (values.get("athlete") or "").strip().casefold() == default.casefold():
            values["athlete"] = ""  # shown as the placeholder; saving fills it in again
        draft = self.drafts.pop(note["id"], None)
        self.applying = True
        for name, value in values.items():
            if name in self.touched:
                continue  # a manual edit wins over a late transcription
            self.set_value(name, value)
        if draft:
            text, fields = draft
            for name, value in {"text": text, **fields}.items():
                self.set_value(name, value)
                self.touched.add(name)
        self.applying = False
        if draft or self.dirty and fresh:
            self.dirty = True  # merged with a newer revision: save the manual edit on top of it
            self.timer.start(AUTOSAVE_MS)
        elif fresh and not self.dirty and self.save_request is None:
            self.show_note_state()
        self.refresh_state()

    def set_value(self, name, value):
        value = value or ""
        if name == "text":
            if self.text.toPlainText() != value:
                self.text.setPlainText(value)
        elif name == "description":
            if self.description.toPlainText() != value:
                self.description.setPlainText(value)
        elif name in ("athlete", "trick"):
            field = getattr(self, name)
            if field.text() != value:
                field.setText(value)
        else:
            group = self.direction_buttons if name == "direction" else self.rating_buttons
            for key, chip in group.items():
                chip.setChecked(key == value)
                chip.refresh_icon()

    def values(self):
        fields = {"athlete": self.athlete.text().strip(), "trick": self.trick.text().strip(),
                  "direction": next((key for key, chip in self.direction_buttons.items() if chip.isChecked()), ""),
                  "rating": next((key for key, chip in self.rating_buttons.items() if chip.isChecked()), ""),
                  "description": self.description.toPlainText()}
        return self.text.toPlainText(), fields

    # Editing -------------------------------------------------------------

    def changed(self, widget):
        if self.applying:
            return
        name = {self.athlete: "athlete", self.trick: "trick", self.description: "description", self.text: "text"}[widget]
        self.mark(name)

    def mark(self, name):
        self.touched.add(name)
        self.dirty = True
        self.serial += 1
        self.timer.start(AUTOSAVE_MS)
        self.refresh_unfilled()

    def pick(self, group, key):
        chosen = group[key].isChecked()
        for value, chip in group.items():
            chip.setChecked(chosen and value == key)
            chip.refresh_icon()
        self.mark("direction" if group is self.direction_buttons else "rating")

    def choose_athlete(self, name):
        self.athlete.setText(name)
        self.refresh_chips()

    def choose_trick(self, name):
        self.trick.setText(name)
        self.refresh_chips()

    def flush(self):
        """Save the current edits now (no-op when nothing changed or a save is on its way)."""
        self.timer.stop()
        if not self.dirty or self.note is None:
            return None
        if self.save_request is not None:
            return self.save_request  # saved again when the answer comes
        text, fields = self.values()
        try:
            self.save_request = self.voice.save_note(self.note["id"], self.note["revision"], text, fields, partial=True)
        except (RuntimeError, ValueError) as error:
            self.refuse(str(error), self.note["id"], (text, fields))
            return None
        self.saving_serial, self.saving_note, self.saving_values = self.serial, self.note["id"], (text, fields)
        self.status.setText(tr("Сохраняем…"))
        return self.save_request

    def refuse(self, message, note_id, values):
        self.status.setText(tr("Не сохранено: {v0}").format(v0=message))
        self.status.setStyleSheet(f"color: {theme.UNFILLED};")
        if self.note is None or note_id != self.note["id"]:
            self.drafts[note_id] = values
            self.host.statusBar().showMessage(tr("Заметка другого фрагмента не сохранена: {v0}").format(v0=message))

    def consume(self, event):
        kind = event["kind"]
        if kind == "note_suggestions":
            self.apply_suggestions(event["values"])
        elif kind == "note_settings":
            self.apply_policy()
        elif kind == "stt_started" and self.note and event["note_id"] == self.note["id"]:
            self.status.setText(tr("Распознавание выполняется; можно редактировать текст сейчас"))
        elif kind == "note_saved" and event.get("request_id") == self.save_request:
            self.save_request = None
            saved = event["note"]
            if self.note and saved["id"] == self.note["id"]:
                self.note = saved
                if self.serial == self.saving_serial:
                    self.dirty, self.touched = False, set()
                    self.load(saved)  # the library may have filled the default name
                    self.status.setText(tr("Сохранено"))
                    self.status.setStyleSheet("")
                else:
                    self.timer.start(AUTOSAVE_MS)
            self.refresh_state()
        elif kind == "voice_error" and event.get("request_id") == self.save_request:
            self.save_request = None
            self.refuse(event["message"], self.saving_note, self.saving_values)
            if self.note and self.saving_note == self.note["id"]:
                # Likely a newer revision (a transcription): fetch it, merge, save again.
                self.request_note()
        elif kind in ("note", "note_saved") and self.note and event["note"]["id"] == self.note["id"]:
            had = self.dirty
            self.load(event["note"])
            if had and self.dirty:
                self.timer.start(AUTOSAVE_MS)
        if kind in ("voice_state", "note", "note_saved"):
            self.refresh_state()

    def apply_suggestions(self, values):
        self.suggestions = values
        self.completer.model().setStringList(list(values.get("dictionary", [])))
        self.athlete_completer.model().setStringList(self.athlete_names(values))
        for flow, items, callback in ((self.athlete_flow, values.get("athletes", []), self.choose_athlete),
                                      (self.trick_flow, values.get("tricks", []), self.choose_trick)):
            while flow.count():
                widget = flow.takeAt(0).widget()
                if widget:
                    widget.deleteLater()
            for name in items[:NAME_CHIPS if flow is self.athlete_flow else TRICK_CHIPS]:  # the most frequent first
                chip = Chip(name)
                chip.clicked.connect(lambda checked=False, value=name, call=callback: call(value))
                if flow is self.athlete_flow:
                    self.removable(chip, name)
                flow.addWidget(chip)
        add = Chip("+")
        add.setCheckable(False)
        add.setToolTip(tr("Добавить имя в список"))
        add.clicked.connect(lambda: self.add_name_to(self.choose_athlete))
        self.athlete_flow.addWidget(add)
        card = getattr(self.host, "clip_card", None)
        if card is not None and card.isVisible():
            card.fill()
        self.trick_chips.setVisible(bool(values.get("tricks")))
        self.refresh_chips()

    def athlete_names(self, values):
        """For typing: the list's names, then popular names of the notes' language (both without removed ones)."""
        if "names" in values:
            return list(values["names"])
        from freestyle_video_player.domain.notes import popular_names, trick_language
        names, seen = [], set()
        for name in [*values.get("athletes", []), *popular_names(trick_language(self.voice.note_settings))]:
            if name.casefold() not in seen:
                seen.add(name.casefold())
                names.append(name)
        return names

    # The name list -------------------------------------------------------

    def removable(self, chip, name):
        """Right click on a kayaker chip: take the name out of the list."""
        chip.setToolTip(tr("Правый клик — убрать из списка имён"))
        chip.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        chip.customContextMenuRequested.connect(lambda point, c=chip, n=name: self.name_menu(c, n, point))

    def name_menu(self, chip, name, point):
        menu = QMenu(chip)
        menu.addAction(tr("Убрать «{v0}» из списка имён").format(v0=name), lambda: self.remove_name(name))
        menu.addAction(tr("Список имён…"), self.edit_names)
        menu.popup(chip.mapToGlobal(point))
        self._name_menu = menu  # kept until it closes

    def remove_name(self, name):
        try:
            self.voice.edit_names(remove=[name])
            self.status.setText(tr("«{v0}» убрано из списка имён").format(v0=name))
        except (RuntimeError, ValueError) as error:
            self.status.setText(str(error))

    def ask_name(self, parent=None):
        """The name to add, or "" when the user cancels."""
        from PySide6.QtWidgets import QInputDialog
        current = self.athlete.text().strip()
        known = {name.casefold() for name in self.suggestions.get("athletes", [])}
        name, accepted = QInputDialog.getText(parent or self.host, str(tr("Добавить имя")), str(tr("Имя каякера:")),
                                              text="" if current.casefold() in known else current)
        return " ".join(name.split()) if accepted else ""

    def add_name_to(self, choose, parent=None):
        """Add a name to the list and choose it for this fragment."""
        name = self.ask_name(parent)
        if not name:
            return ""
        try:
            self.voice.edit_names(add=[name])
        except (RuntimeError, ValueError) as error:
            self.status.setText(str(error))
            return ""
        choose(name)
        return name

    def edit_names(self):
        owner = getattr(self.host, "owner", None)
        if owner is not None and hasattr(owner, "edit_names"):
            owner.edit_names(self.host)

    def refresh_chips(self):
        for flow, field in ((self.athlete_flow, self.athlete), (self.trick_flow, self.trick)):
            current = field.text().strip().casefold()
            for index in range(flow.count()):
                chip = flow.itemAt(index).widget()
                if chip:
                    chip.setChecked(chip.text().casefold() == current)
                    chip.refresh_icon()

    def apply_policy(self):
        config = self.voice.note_settings
        self.athlete.setPlaceholderText(tr("Если пусто: ") + config["default_athlete"])
        self.trick_label.setText(tr("Трюк *") if config["require_trick"] else tr("Трюк"))
        self.description_label.setText(tr("Описание *") if config["require_description"] else tr("Описание"))
        self.refresh_unfilled()

    def refresh_unfilled(self):
        if self.cut is None:
            self.unfilled.hide()
            return
        try:
            validate_required_fields(self.values()[1], self.voice.note_settings)
            self.unfilled.hide()
        except ValueError:
            missing = [str(label) for key, field, label in (("require_trick", "trick", tr("трюк")),
                                                            ("require_description", "description", tr("описание")))
                       if self.voice.note_settings[key] and not self.values()[1][field].strip()]
            self.unfilled.setText(tr("Не заполнено: {v0}").format(v0=", ".join(missing) or tr("трюк")))
            self.unfilled.show()

    def refresh_record(self):
        busy = bool(self.voice.busy)
        if self.record.isHidden() != busy:
            self.record.setVisible(not busy)
            self.voice_stop.setVisible(busy)
            self.voice_cancel.setVisible(busy)
        self.record.setEnabled(bool(self.cut) and self.host.can_mark())

    def refresh_state(self):
        self.refresh_record()
        note = self.note or {}
        self.text_label.setVisible(bool(note.get("edited_text") or note.get("audio_file") or self.text.toPlainText()))
        self.text.setVisible(self.text_label.isVisible())
        self.refresh_unfilled()

    def show_note_state(self):
        """The status line for a freshly read note: transcription state or the autosave hint."""
        note = self.note or {}
        state = None
        if note.get("audio_file"):
            state = {"running": tr("Распознавание выполняется; можно редактировать текст сейчас"),
                     "pending": tr("Аудио сохранено; для распознавания нужна локальная модель"),
                     "error": tr("Распознавание не завершено. Оригинал сохранён; можно повторить"),
                     "interrupted": tr("Распознавание прервано; можно повторить")}.get(note.get("stt_state"))
        if note.get("capture_state") == "recording":
            state = tr("Голос записывается; текст можно редактировать сейчас")
        self.status.setStyleSheet("")
        self.status.setText(state or tr("Сохраняется автоматически"))
        self.refresh_keys()

    def refresh_keys(self):
        bindings = self.host.bindings
        self.begin_key, self.end_key = bindings.get("mark_in", ""), bindings.get("mark_out", "")
        self.begin.setToolTip(str(tr("Начало фрагмента")) + (f" ({self.begin_key})" if self.begin_key else ""))
        self.end.setToolTip(str(tr("Конец фрагмента")) + (f" ({self.end_key})" if self.end_key else ""))
        self.record.set_key(bindings.get("voice_record", ""))
        self.back_to_video.set_key(bindings.get("note_panel", ""))
        self.close_button.setToolTip(str(tr("Закрыть заметку")) + " (Esc)")

    def refresh_mode(self):
        fullscreen = self.host.isFullScreen()
        self.back_to_video.setVisible(fullscreen)
        self.close_button.setVisible(not fullscreen)
        self.refresh_state()

    # Keys ----------------------------------------------------------------

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress and watched in (self.description, self.text):
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                self.enter()
                return True
        return super().eventFilter(watched, event)

    def enter(self):
        """Enter: save and go to the next fragment."""
        if self.sender() in (self.begin, self.end):
            self.retime_from_fields("begin" if self.sender() is self.begin else "end")
        self.go(1)

    def go(self, step):
        cuts = self.host.cuts
        if not cuts.count():
            return
        rows = [row for row in range(cuts.count()) if self.cut and self.host.cut_of(cuts.item(row))["id"] == self.cut["id"]]
        row = (rows[0] if rows else -1) + step
        self.flush()
        if 0 <= row < cuts.count():
            self.host.focus_cut(row)
        else:
            self.status.setText(tr("Это последний фрагмент") if step > 0 else tr("Это первый фрагмент"))

    # Times ---------------------------------------------------------------

    def retime_from_fields(self, which):
        if not self.cut or self.retime_request:
            return
        try:
            begin, end = parse_clock(self.begin.text()), parse_clock(self.end.text())
        except ValueError as error:
            self.status.setText(str(error))
            return
        if (rational(begin), rational(end)) == (rational(self.cut_seconds("begin")), rational(self.cut_seconds("end"))):
            return
        self.retime(begin, end)

    def cut_seconds(self, key):
        return seconds(self.cut[key])

    def set_bound(self, which, position):
        """I / O with the panel open: move the fragment's start or end to the current frame."""
        if not self.cut:
            return
        begin, end = self.cut_seconds("begin"), self.cut_seconds("end")
        begin, end = (position, end) if which == "begin" else (begin, position)
        self.retime(begin, end)

    def retime(self, begin, end):
        try:
            if seconds(end) <= seconds(begin):
                raise ValueError(tr("Конец должен быть позже начала"))
            self.retime_request = self.host.retime_cut(self.cut["id"], rational(seconds(begin)), rational(seconds(end)))
            self.status.setText(tr("Сохраняем время фрагмента…"))
        except (RuntimeError, ValueError) as error:
            self.status.setText(str(error))
            self.show_times()

    def cut_retimed(self, cut, error=None):
        self.retime_request = None
        if error:
            self.status.setText(tr("Время не изменено: {v0}").format(v0=error))
            self.show_times()
        elif cut and self.cut and cut["id"] == self.cut["id"]:
            self.cut = cut
            self.begin.setText(clock_text(cut["begin"], True))
            self.end.setText(clock_text(cut["end"], True))
            self.status.setText(tr("Время фрагмента изменено"))

    # «Ещё» ---------------------------------------------------------------

    def fill_more_menu(self):
        menu, note = self.more_menu, self.note or {}
        menu.clear()
        has_audio = bool(note.get("audio_file"))
        for title, callback, enabled in (
                (tr("Прослушать оригинал"), self.play, has_audio and not self.voice.busy),
                (tr("Распознать снова"), lambda: self.voice.retry(note["id"]), has_audio and note.get("stt_state") != "running"),
                (tr("Взять распознанный текст"), self.use_raw, bool(note.get("transcript_raw"))),
                (tr("Заполнить поля из текста"), self.parse, bool(self.text.toPlainText().strip())),
                (tr("Список имён…"), self.edit_names, True),
                (None, None, None),
                (tr("Начало — текущий кадр"), lambda: self.set_bound("begin", self.host.cut_position()), bool(self.cut)),
                (tr("Конец — текущий кадр"), lambda: self.set_bound("end", self.host.cut_position()), bool(self.cut)),
                (None, None, None),
                (tr("Удалить фрагмент с заметкой…"), self.delete, bool(self.cut))):
            if title is None:
                menu.addSeparator()
                continue
            action = menu.addAction(title, callback)
            action.setEnabled(bool(enabled))

    def use_raw(self):
        self.text.setPlainText((self.note or {}).get("transcript_raw", ""))
        self.text_label.show()
        self.text.show()

    def parse(self):
        fields = parse_note(self.text.toPlainText(), self.voice.dictionary, self.voice.note_settings)
        fields["rating"] = self.values()[1]["rating"]
        self.applying = True
        for name in FIELDS:
            self.set_value(name, fields.get(name, ""))
        self.applying = False
        for name in FIELDS:
            self.mark(name)
        self.status.setText(tr("Поля заполнены из текста"))

    def delete(self):
        if self.voice.busy:
            self.status.setText(tr("Дождитесь окончания записи или сохранения"))
            return
        answer = QMessageBox.question(self, tr("Удалить фрагмент"),
                                      tr("Удалить фрагмент и его заметку? Вернуть можно кнопкой «Отменить последнее»."))
        if answer == QMessageBox.StandardButton.Yes:
            self.timer.stop()
            self.dirty = False
            self.host.delete_cut(self.cut["id"])

    def play(self):
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        if self.player is None:
            self.player = QMediaPlayer(self)
            self.audio = QAudioOutput(self)
            self.player.setAudioOutput(self.audio)
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.stop()
        else:
            self.player.setSource(QUrl.fromLocalFile(self.note["audio_file"]))
            self.player.play()

    # Closing -------------------------------------------------------------

    def close_panel(self):
        self.flush()
        if self.player:
            self.player.stop()
        self.hide()
        self.host.note_panel_closed()

    def cut_removed(self, cut_ids):
        if self.cut and self.cut["id"] not in cut_ids:
            self.timer.stop()
            self.cut = self.note = None
            self.dirty = False
            self.close_panel()
