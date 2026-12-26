"""Editable text and suggested labels. Description never supplies structured fields."""

from freestyle_video_player.application.i18n import tr

import copy
from uuid import uuid4

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from freestyle_video_player.domain.clips import rational
from freestyle_video_player.domain.multicam import clock_text, parse_clock
from freestyle_video_player.domain.notes import apply_note_defaults, note_settings, parse_note, trick_name, validate_required_fields

from freestyle_video_player.ui.localized_widgets import QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton


class NoteSettingsDialog(QDialog):
    save_requested = Signal(object)

    def __init__(self, values, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Настройки заметок"))
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setMinimumSize(460, 400)
        self.resize(540, 430)
        self.request = None
        self.saving = False
        layout = QVBoxLayout(self)
        hint = QLabel(tr("Выберите, какие поля нужны для сохранения заметки и экспорта фрагментов."))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.require_trick = QCheckBox(tr("Трюк обязателен"))
        self.require_trick.setChecked(values["require_trick"])
        self.require_description = QCheckBox(tr("Описание обязательно"))
        self.require_description.setChecked(values["require_description"])
        layout.addWidget(self.require_trick)
        layout.addWidget(self.require_description)
        form = QFormLayout()
        self.default_athlete = QLineEdit(values["default_athlete"])
        self.default_athlete.setMaxLength(200)
        form.addRow(tr("Имя по умолчанию"), self.default_athlete)
        self.language = QComboBox()
        for title, code in ((tr("Определять автоматически"), "auto"), ("Русский", "ru"), ("English", "en"), ("Español", "es")):
            self.language.addItem(title, code)
        self.language.setCurrentIndex(max(0, self.language.findData(values.get("language", "auto"))))
        self.language.setToolTip(tr("На каком языке вы диктуете заметки. Точный язык распознаётся надёжнее автоопределения."))
        form.addRow(tr("Язык голосовых заметок"), self.language)
        layout.addLayout(form)
        hint = QLabel(tr("Если имя не указано, подставится это значение. Продиктованное или введённое имя сохранится.\n\nЧтобы экспортировать фрагмент без диктовки, отключите оба обязательных поля. Файлы без трюка попадут в папку «Без трюка»."))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setText(tr("Сохранить"))
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("Отмена"))
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    def save(self):
        try:
            values = note_settings({"require_trick": self.require_trick.isChecked(),
                                    "require_description": self.require_description.isChecked(),
                                    "default_athlete": self.default_athlete.text(),
                                    "language": self.language.currentData()})
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.saving = True
        self.buttons.setEnabled(False)
        self.status.setText(tr("Сохраняем настройки…"))
        self.save_requested.emit(values)

    def consume(self, event):
        if event.get("request_id") != self.request:
            return
        if event["kind"] == "note_settings":
            self.saving = False
            self.accept()
        elif event["kind"] == "voice_error":
            self.saving = False
            self.buttons.setEnabled(True)
            self.status.setText(event["message"])

    def done(self, result):
        if not self.saving:
            super().done(result)

    def closeEvent(self, event):
        if self.saving:
            event.ignore()
        else:
            super().closeEvent(event)


class NoteDialog(QDialog):
    def __init__(self, note, voice, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Заметка к фрагменту"))
        self.resize(720, 680)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.voice = voice
        self.note = note
        self.dirty = self.saving = False
        self.request = None
        self.player = None
        layout = QVBoxLayout(self)
        hint = self.hint = QLabel()
        hint.setTextFormat(Qt.TextFormat.PlainText)
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        capture_row = QHBoxLayout()
        bindings = getattr(parent, "bindings", {})
        stop_key, cancel_key = bindings.get("voice_stop", "F8"), bindings.get("voice_cancel", "Shift+F8")
        self.stop_capture = QPushButton(tr("Завершить запись") + (f" · {stop_key}" if stop_key else ""))
        self.cancel_capture = QPushButton(tr("Отменить запись") + (f" · {cancel_key}" if cancel_key else ""))
        self.stop_capture.clicked.connect(lambda: voice.stop())
        self.cancel_capture.clicked.connect(lambda: voice.stop("cancel"))
        capture_row.addWidget(self.stop_capture)
        capture_row.addWidget(self.cancel_capture)
        layout.addLayout(capture_row)
        for sequence, button in ((stop_key, self.stop_capture), (cancel_key, self.cancel_capture)):
            if not sequence:
                continue
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.setAutoRepeat(False)
            shortcut.activated.connect(lambda b=button: b.click() if b.isEnabled() else None)
        self.text = QPlainTextEdit()
        self.text.setMinimumHeight(80)
        self.text.setMaximumHeight(145)
        self.text.setPlaceholderText(tr("Голосовая расшифровка или текстовая заметка"))
        layout.addWidget(self.text, 2)
        row = QHBoxLayout()
        self.play_audio = QPushButton(tr("Прослушать оригинал"))
        self.play_audio.clicked.connect(self.play)
        self.retry_button = QPushButton(tr("Распознать снова"))
        self.retry_button.clicked.connect(lambda: voice.retry(self.note["id"]))
        use_raw = QPushButton(tr("Взять распознанный текст"))
        self.use_raw = use_raw
        use_raw.clicked.connect(lambda: self.text.setPlainText(self.note["transcript_raw"]))
        row.addWidget(self.play_audio)
        row.addWidget(self.retry_button)
        row.addWidget(use_raw)
        layout.addLayout(row)
        parse = QPushButton(tr("Заполнить поля из первых двух частей"))
        parse.clicked.connect(self.parse)
        layout.addWidget(parse)
        form = QFormLayout()
        self.athlete, self.trick = QLineEdit(), QLineEdit()
        self.direction, self.rating = QComboBox(), QComboBox()
        for title, value in ((tr("Не указано"), ""), (tr("Левый"), "left"), (tr("Правый"), "right")):
            self.direction.addItem(title, value)
        for title, value in ((tr("Без оценки"), ""), (tr("Удачно"), "good"), (tr("Неудачно"), "bad")):
            self.rating.addItem(title, value)
        self.description = QPlainTextEdit()
        self.description.setMinimumHeight(50)
        self.description.setMaximumHeight(80)
        self.trick_label, self.description_label = QLabel(), QLabel()
        for title, field in ((tr("Каякер"), self.athlete), (self.trick_label, self.trick), (tr("Направление"), self.direction),
                             (tr("Ручная оценка"), self.rating), (self.description_label, self.description)):
            form.addRow(title, field)
        layout.addLayout(form)
        self.apply_policy()
        # A note opened from the review window belongs to a saved fragment:
        # its start/end can be moved and the fragment deleted from here.
        self.cut_editor = parent if hasattr(parent, "cut_for_clip") else None
        self.cut = self.cut_editor.cut_for_clip(note["clip_id"]) if self.cut_editor else None
        self.cut_request = None
        if self.cut:
            self._build_cut_row(layout)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setText(tr("Сохранить заметку"))
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("Отмена"))
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.apply(note)
        for widget in (self.text, self.athlete, self.trick, self.description):
            widget.textChanged.connect(self.changed)
        for widget in (self.direction, self.rating):
            widget.currentIndexChanged.connect(self.changed)

    def changed(self, *args):
        self.dirty = True

    def _build_cut_row(self, layout):
        row = QHBoxLayout()
        row.addWidget(QLabel(tr("Время фрагмента: с")))
        self.cut_begin, self.cut_end = QLineEdit(), QLineEdit()
        for field, title in ((self.cut_begin, None), (self.cut_end, tr("по"))):
            if title:
                row.addWidget(QLabel(title))
            field.setPlaceholderText("00:00:00.000")
            field.setToolTip(tr("Часы:минуты:секунды.миллисекунды; можно ввести только секунды"))
            field.setMaximumWidth(120)
            row.addWidget(field)
            now = QPushButton(tr("Сейчас"))
            now.setToolTip(tr("Подставить текущую позицию видео"))
            now.clicked.connect(lambda checked=False, target=field: target.setText(clock_text(self.cut_editor.cut_position(), True)))
            row.addWidget(now)
        self.apply_time = QPushButton(tr("Изменить время"))
        self.apply_time.clicked.connect(self.retime)
        row.addWidget(self.apply_time)
        row.addStretch(1)
        self.delete_cut = QPushButton(tr("Удалить фрагмент с заметкой"))
        self.delete_cut.setToolTip(tr("Вернуть можно кнопкой «Отменить последнее»"))
        self.delete_cut.clicked.connect(self.delete)
        row.addWidget(self.delete_cut)
        layout.addLayout(row)
        self.show_cut(self.cut)

    def show_cut(self, cut):
        self.cut = cut
        self.cut_begin.setText(clock_text(cut["begin"], True))
        self.cut_end.setText(clock_text(cut["end"], True))

    def retime(self):
        if self.cut_request:
            return
        try:
            begin, end = parse_clock(self.cut_begin.text()), parse_clock(self.cut_end.text())
            if end <= begin:
                raise ValueError(tr("Конец должен быть позже начала"))
            self.cut_request = self.cut_editor.retime_cut(self.cut["id"], rational(begin), rational(end))
        except (RuntimeError, ValueError) as error:
            self.status.setText(str(error))
            return
        if self.cut_request:
            self.apply_time.setEnabled(False)
            self.status.setText(tr("Сохраняем время фрагмента…"))

    def cut_retimed(self, cut, error=None):
        self.cut_request = None
        self.apply_time.setEnabled(True)
        if error:
            self.status.setText(tr("Время не изменено: {v0}").format(v0=error))
        elif cut:
            self.show_cut(cut)
            self.status.setText(tr("Время фрагмента изменено"))

    def delete(self):
        if self.voice.busy or self.saving:
            self.status.setText(tr("Дождитесь окончания записи или сохранения"))
            return
        answer = QMessageBox.question(self, tr("Удалить фрагмент"),
                                      tr("Удалить фрагмент и его заметку? Вернуть можно кнопкой «Отменить последнее»."))
        if answer == QMessageBox.StandardButton.Yes and self.cut_editor.delete_cut(self.cut["id"]):
            self.dirty = False
            self.reject()

    def apply_policy(self):
        config = self.voice.note_settings
        self.athlete.setPlaceholderText(tr("Если пусто: ") + config["default_athlete"])
        self.trick_label.setText(tr("Трюк *") if config["require_trick"] else tr("Трюк (необязательно)"))
        self.description_label.setText(tr("Описание *") if config["require_description"] else tr("Описание (необязательно)"))
        self.trick.setPlaceholderText(tr("Обязательно") if config["require_trick"] else tr("Можно пропустить"))
        self.description.setPlaceholderText(tr("Обязательно") if config["require_description"] else tr("Можно пропустить"))
        required = [label for key, label in (("require_trick", tr("трюк")), ("require_description", tr("описание"))) if config[key]]
        self.hint.setText(tr("Диктовка: имя каякера, трюк, описание. Пустые части можно оставить между запятыми.\n") +
                          (tr("Обязательные поля: ") + ", ".join(required) + ". " if required else tr("Трюк и описание можно пропустить. ")) +
                          tr("Если имя не указано: «") + config["default_athlete"] + tr("». Настройки: Заметки → Настройки заметок…"))

    def apply_fields(self, fields):
        fields = apply_note_defaults(fields, self.voice.note_settings)
        self.athlete.setText(fields.get("athlete", ""))
        self.trick.setText(fields.get("trick", ""))
        self.direction.setCurrentIndex(max(0, self.direction.findData(fields.get("direction", ""))))
        self.rating.setCurrentIndex(max(0, self.rating.findData(fields.get("rating", ""))))
        self.description.setPlainText(fields.get("description", ""))

    def apply(self, note):
        self.note = note
        if not self.dirty:
            self.text.setPlainText(note["edited_text"])
            self.apply_fields(note["fields"])
            self.dirty = False
        has_audio = bool(note["audio_file"])
        self.play_audio.setEnabled(has_audio and not self.voice.busy)
        self.retry_button.setEnabled(has_audio and note["stt_state"] != "running")
        self.use_raw.setEnabled(bool(note["transcript_raw"]))
        capturing = self.voice.busy
        self.stop_capture.setEnabled(capturing)
        self.cancel_capture.setEnabled(capturing)
        self.stop_capture.setVisible(capturing)
        self.cancel_capture.setVisible(capturing)
        message = {"running": tr("Распознавание выполняется; можно редактировать текст сейчас"),
                   "pending": tr("Аудио сохранено; для распознавания нужна локальная модель"),
                   "error": tr("Распознавание не завершено. Оригинал сохранён; можно повторить"),
                   "interrupted": tr("Распознавание прервано; можно повторить"), "ready": tr("Расшифровка готова. Проверьте предложенные поля")}.get(note["stt_state"], tr("Текстовая заметка"))
        if note["capture_state"] == "text":
            message = tr("Текстовая заметка")
        elif note["capture_state"] == "recording":
            message = tr("Голос записывается; текст можно редактировать сейчас")
        if note["capture_state"] == "partial":
            message += tr(" · запись восстановлена или завершена досрочно")
        if note["capture_state"] == "error":
            message = note.get("capture_reason") or tr("Микрофон недоступен; заметка доступна для ввода текста")
        if note["user_edited"]:
            message += tr(" · ручная редакция сохранена")
        if note["stt_state"] == "ready":
            try:
                validate_required_fields(note["fields"], self.voice.note_settings)
            except ValueError as error:
                message += " · " + str(error)
        self.status.setText(message)

    def parse(self):
        fields = parse_note(self.text.toPlainText(), self.voice.dictionary, self.voice.note_settings)
        fields["rating"] = self.rating.currentData()
        self.apply_fields(fields)
        self.dirty = True
        try:
            validate_required_fields(fields, self.voice.note_settings)
            self.status.setText(tr("Поля заполнены. Проверьте их и сохраните заметку"))
        except ValueError as error:
            self.status.setText(str(error))

    def save(self):
        if self.saving:
            return
        fields = {"athlete": self.athlete.text().strip(), "trick": self.trick.text().strip(),
                  "direction": self.direction.currentData(), "rating": self.rating.currentData(),
                  "description": self.description.toPlainText()}
        try:
            fields = apply_note_defaults(fields, self.voice.note_settings)
            validate_required_fields(fields, self.voice.note_settings)
            self.request = self.voice.save_note(self.note["id"], self.note["revision"], self.text.toPlainText(), fields)
            self.saving = True
            self.buttons.setEnabled(False)
            self.status.setText(tr("Сохраняем заметку…"))
        except (RuntimeError, ValueError) as error:
            self.status.setText(str(error))

    def consume(self, event):
        if event["kind"] == "note_settings":
            self.apply_policy()
        if event["kind"] == "stt_started" and event["note_id"] == self.note["id"]:
            self.retry_button.setEnabled(False)
            self.status.setText(tr("Распознавание выполняется; можно редактировать текст сейчас"))
        if event["kind"] in ("note", "note_saved") and event["note"]["id"] == self.note["id"]:
            if event["kind"] == "note_saved" and event.get("request_id") == self.request:
                self.saving = False
                self.accept()
            else:
                self.apply(event["note"])
        elif event["kind"] == "voice_error" and event.get("request_id") == self.request:
            self.saving = False
            self.buttons.setEnabled(True)
            self.status.setText(event["message"])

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

    def done(self, result):
        if self.saving:
            return
        if self.player:
            self.player.stop()
        super().done(result)

    def closeEvent(self, event):
        if self.saving:
            event.ignore()
        else:
            super().closeEvent(event)


class DictionaryDialog(QDialog):
    save_requested = Signal(object)

    def __init__(self, value, parent=None, language="en"):
        super().__init__(parent)
        self.value = copy.deepcopy(value)
        self.language = language  # the notes' language: its name of each trick is shown and edited
        self.request = None
        self.saving = False
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(tr("Словарь трюков"))
        self.resize(750, 600)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(tr("Названия и варианты произношения. Описание заметки не участвует в поиске трюка")))
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.table = QTableWidget(len(value["entries"]), 2)
        self.table.setHorizontalHeaderLabels([tr("Трюк"), tr("Варианты через запятую")])
        for index, entry in enumerate(value["entries"]):
            self.table.setItem(index, 0, QTableWidgetItem(trick_name(entry, language)))
            self.table.setItem(index, 1, QTableWidgetItem(", ".join(entry["aliases"])))
        self.table.setColumnWidth(0, 240)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)
        add = QPushButton(tr("Добавить трюк"))
        add.clicked.connect(lambda: self.table.insertRow(self.table.rowCount()))
        layout.addWidget(add)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.buttons = buttons
        buttons.button(QDialogButtonBox.StandardButton.Save).setText(tr("Сохранить словарь"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("Отмена"))
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def save(self):
        entries = []
        for index in range(self.table.rowCount()):
            name = self.table.item(index, 0)
            aliases = self.table.item(index, 1)
            if not name or not name.text().strip():
                continue
            entry = dict(self.value["entries"][index]) if index < len(self.value["entries"]) else {"id": "custom-" + uuid4().hex}
            entry["aliases"] = [x.strip() for x in (aliases.text() if aliases else "").split(",") if x.strip()]
            if self.language in entry.get("names", {}):
                entry["names"] = {**entry["names"], self.language: name.text().strip()}
            else:
                entry["name"] = name.text().strip()
            entries.append(entry)
        self.value["entries"] = entries
        self.saving = True
        self.buttons.setEnabled(False)
        self.save_requested.emit(self.value)

    def done(self, result):
        if not self.saving:
            super().done(result)


class NamesDialog(QDialog):
    """Kayaker names offered while typing, on the cards and to speech recognition.

    Unticked names are taken out of the list (the notes keep them); names can be added by hand.
    """

    save_requested = Signal(object)
    SOURCES = {"added": "Добавлено вручную", "library": "Из заметок библиотеки", "popular": "Популярное имя"}

    def __init__(self, parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QListWidget
        self.request = None
        self.saving = False
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(tr("Имена каякеров"))
        self.resize(460, 560)
        layout = QVBoxLayout(self)
        hint = QLabel(tr("Имена для подсказок при вводе, карточки после записи фрагмента и распознавания речи. "
                         "Снимите галочку, чтобы убрать имя из списка; в заметках оно останется."))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.status = QLabel(tr("Загружаем имена…"))
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Найти имя"))
        self.search.textChanged.connect(self.filter)
        layout.addWidget(self.search)
        self.list = QListWidget()
        self.list.itemChanged.connect(self.mark_item)
        layout.addWidget(self.list, 1)
        row = QHBoxLayout()
        self.new_name = QLineEdit()
        self.new_name.setPlaceholderText(tr("Новое имя"))
        self.new_name.returnPressed.connect(self.add)
        self.add_button = QPushButton(tr("Добавить имя"))
        self.add_button.clicked.connect(self.add)
        row.addWidget(self.new_name, 1)
        row.addWidget(self.add_button)
        layout.addLayout(row)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setText(tr("Сохранить"))
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("Отмена"))
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)
        self.buttons.setEnabled(False)  # until the names arrive
        layout.addWidget(self.buttons)

    def apply(self, value):
        """``value`` from the library: added, removed, library and popular names."""
        self.list.clear()
        removed = {name.casefold() for name in value.get("removed", [])}
        seen = set()
        for source in ("added", "library", "popular", "removed"):
            for name in value.get(source, []):
                if name.casefold() in seen:
                    continue
                seen.add(name.casefold())
                self.item(name, "added" if source == "removed" else source, name.casefold() not in removed)
        self.status.setText(tr("Имён в списке: {v0}").format(v0=sum(self.checked(row) for row in range(self.list.count()))))
        self.buttons.setEnabled(True)
        self.filter()

    def item(self, name, source, checked=True):
        from PySide6.QtWidgets import QListWidgetItem
        item = QListWidgetItem(name)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        item.setData(Qt.ItemDataRole.UserRole, source)
        item.setToolTip(str(tr(self.SOURCES[source])))
        self.list.addItem(item)
        self.mark_item(item)
        return item

    @staticmethod
    def mark_item(item):
        """A name taken out of the list is grey and struck through."""
        from PySide6.QtGui import QBrush, QColor
        from freestyle_video_player.ui import theme
        out = item.checkState() != Qt.CheckState.Checked
        font = item.font()
        if font.strikeOut() != out:
            font.setStrikeOut(out)
            item.setFont(font)
            item.setForeground(QBrush(QColor(theme.MUTED)) if out else QBrush())

    def checked(self, row):
        return self.list.item(row).checkState() == Qt.CheckState.Checked

    def add(self):
        name = " ".join(self.new_name.text().split())
        if not name:
            return
        for row in range(self.list.count()):
            item = self.list.item(row)
            if item.text().casefold() == name.casefold():
                item.setCheckState(Qt.CheckState.Checked)
                self.list.scrollToItem(item)
                break
        else:
            self.list.scrollToItem(self.item(name, "added"))
        self.new_name.clear()
        self.search.clear()

    def filter(self, *args):
        text = self.search.text().strip().casefold()
        for row in range(self.list.count()):
            item = self.list.item(row)
            item.setHidden(bool(text) and text not in item.text().casefold())

    def values(self):
        added, removed = [], []
        for row in range(self.list.count()):
            item = self.list.item(row)
            if not self.checked(row):
                removed.append(item.text())
            elif item.data(Qt.ItemDataRole.UserRole) == "added":
                added.append(item.text())
        return {"added": added, "removed": removed}

    def save(self):
        self.saving = True
        self.buttons.setEnabled(False)
        self.save_requested.emit(self.values())

    def consume(self, event):
        if event.get("request_id") != self.request:
            return
        if event["kind"] == "athlete_names":
            self.apply(event["values"])
        elif event["kind"] == "note_suggestions":
            self.saving = False
            self.accept()
        elif event["kind"] == "voice_error":
            self.saving = False
            self.buttons.setEnabled(True)
            self.status.setText(event["message"])

    def done(self, result):
        if not self.saving:
            super().done(result)
