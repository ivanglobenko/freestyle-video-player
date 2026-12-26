"""Fullscreen controls drawn over the video.

Native video surfaces (mpv windows) cannot have Qt widgets on top of them, so
the bottom bar and the after-clip card are small frameless tool windows that
float over the fullscreen window. They never take keyboard focus, and since
they are not in the layout the video does not move when they appear.
"""

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout

from freestyle_video_player.application.i18n import tr
from freestyle_video_player.ui import theme
from freestyle_video_player.ui.localized_widgets import QLabel, QWidget
from freestyle_video_player.ui.note_panel import NAME_CHIPS, TRICK_CHIPS, Chip, FlowLayout
from freestyle_video_player.ui.review_widgets import ActionButton, TimelineSlider, icon

BAR_HEIGHT = 72
CARD_SECONDS = 6


class OverlayWindow(QWidget):
    """A frameless window over the fullscreen video that never takes focus."""

    def __init__(self, parent):
        super().__init__(parent, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowDoesNotAcceptFocus | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def event(self, event):
        if event.type() == QEvent.Type.WindowActivate and self.parentWidget():
            # Where the platform activates it anyway, hand the keyboard back to the video window.
            QTimer.singleShot(0, self.parentWidget().activateWindow)
        return super().event(event)

    def no_focus(self):
        from PySide6.QtWidgets import QWidget as NativeWidget  # all children, not only the localized class
        for widget in self.findChildren(NativeWidget):
            widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def hovered(self):
        from PySide6.QtGui import QCursor
        return self.isVisible() and self.frameGeometry().contains(QCursor.pos())


class FullscreenBar(OverlayWindow):
    """«, play, », time, the scale with fragment marks, fragment start/end, notes."""

    def __init__(self, host):
        super().__init__(host.owner)
        self.host = host
        self.setObjectName("fullscreenBar")
        self.setStyleSheet(f"QWidget#fullscreenBar {{ background: {theme.BACKGROUND}; }}")
        row = QHBoxLayout(self)
        row.setContentsMargins(20, 14, 20, 14)
        row.setSpacing(10)
        self.back = ActionButton(tr("Назад на 3 секунды"), "rewind")
        self.play = ActionButton(tr("Воспроизведение / пауза"), "play")
        self.play.setObjectName("play")
        self.play.setIcon(icon("play", theme.ACCENT_TEXT))
        self.forward = ActionButton(tr("Вперёд на 3 секунды"), "fast_forward")
        for button, action in ((self.back, lambda: host.seek_delta(-3)), (self.play, host.toggle_play),
                               (self.forward, lambda: host.seek_delta(3))):
            button.set_compact(True)
            button.setFixedWidth(theme.BUTTON_HEIGHT)
            button.clicked.connect(action)
            row.addWidget(button)
        self.time = QLabel()
        self.time.setStyleSheet("padding: 0 6px;")
        row.addWidget(self.time)
        self.slider = TimelineSlider()
        self.slider.sliderPressed.connect(host.scrub_start)
        self.slider.sliderReleased.connect(lambda: host.scrub_to(self.slider.value()))
        self.slider.marker_clicked.connect(host.select_cut)
        row.addWidget(self.slider, 1)
        self.mark = ActionButton(tr("Начало фрагмента"), primary=True)
        self.mark.clicked.connect(host.mark_toggle)
        self.notes = ActionButton(tr("Заметки"), "note")
        self.notes.set_icon_in_full(True)
        self.notes.clicked.connect(host.toggle_note_panel)
        row.addWidget(self.mark)
        row.addWidget(self.notes)
        self.no_focus()
        self._shown = None

    def sync(self):
        host = self.host
        self.time.setText(host.time.text().replace(".000 /", " /"))
        if not self.slider.isSliderDown():
            self.slider.setRange(host.slider.minimum(), host.slider.maximum())
            self.slider.setValue(host.slider.value())
        self.slider.set_markers(host.slider.markers)
        self.slider.set_presence(host.slider.presence)
        playing = bool(host.controller and host.controller.playing)
        if self._shown != playing:
            self._shown = playing
            self.play.setIcon(icon("pause" if playing else "play", theme.ACCENT_TEXT))
        text = tr("Конец фрагмента") if host.draft is not None else tr("Начало фрагмента")
        if self.mark.text() != str(text):
            self.mark.setText(text)
        self.mark.set_key(host.bindings.get("mark_toggle", ""))
        self.notes.set_key(host.bindings.get("note_panel", ""))
        self.mark.setEnabled(host.can_mark())

    def place(self, area: QRect):
        self.setGeometry(QRect(area.left(), area.bottom() - BAR_HEIGHT + 1, area.width(), BAR_HEIGHT))


class ClipCard(OverlayWindow):
    """Shown for a few seconds after a fragment is saved: quick trick, kayaker and grade."""

    closed = Signal()

    def __init__(self, host):
        super().__init__(host.owner)
        self.host, self.cut, self.picked = host, None, {}
        self.setObjectName("clipCard")
        self.setStyleSheet(f"QWidget#clipCard {{ background: {theme.PANEL}; border: 1px solid {theme.BORDER};"
                           f" border-radius: 10px; }}")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)
        head = QHBoxLayout()
        self.title = QLabel()
        self.title.setStyleSheet("font-weight: 700;")
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        head.addWidget(self.title, 1)
        self.whole = ActionButton(tr("Вся заметка"))
        self.whole.clicked.connect(self.open_note)
        self.close_button = ActionButton(tr("Закрыть"), "close")
        self.close_button.set_compact(True)
        self.close_button.setFixedWidth(theme.BUTTON_HEIGHT)
        self.close_button.clicked.connect(self.dismiss)
        head.addWidget(self.whole)
        head.addWidget(self.close_button)
        layout.addLayout(head)
        # The kayaker first, then the trick and the grade (as on the fragment cards).
        self.people_box, self.tricks_box, self.grades_box = QWidget(), QWidget(), QWidget()
        self.people = FlowLayout(self.people_box)
        self.tricks = FlowLayout(self.tricks_box)
        self.grades = FlowLayout(self.grades_box)
        for box in (self.people_box, self.tricks_box, self.grades_box):
            layout.addWidget(box)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.expire)
        self.no_focus()

    def show_for(self, cut, number):
        self.cut, self.picked = cut, {}
        self.title.setText(tr("Фрагмент {v0} сохранён: кто и какой трюк?").format(v0=number))
        self.whole.set_key(self.host.bindings.get("note_panel", ""))
        self.fill()
        self.restart()
        self.show()
        self.raise_()

    def fill(self):
        """Chips from the library's frequent tricks and kayakers (they may arrive after the card)."""
        values = self.host.note_panel.suggestions
        for flow in (self.tricks, self.people, self.grades):
            while flow.count():
                widget = flow.takeAt(0).widget()
                if widget:
                    widget.deleteLater()
        panel = self.host.note_panel
        for name in values.get("athletes", [])[:NAME_CHIPS]:
            panel.removable(self.add(self.people, name, "athlete"), name)
        plus = Chip("+")
        plus.setCheckable(False)
        plus.setToolTip(tr("Добавить имя в список"))
        plus.clicked.connect(self.add_name)
        self.people.addWidget(plus)
        for name in values.get("tricks", [])[:TRICK_CHIPS]:
            self.add(self.tricks, name, "trick")
        for value, label in (("good", tr("Удачно")), ("bad", tr("Неудачно"))):
            self.add(self.grades, label, "rating", value)
        self.no_focus()
        self.adjustSize()

    def add(self, flow, label, field, value=None):
        chip = Chip(label)
        chip.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        value = value if value is not None else label
        chip.clicked.connect(lambda checked=False, f=field, v=value, c=chip: self.pick(f, v, c))
        chip.field = field
        chip.setChecked(getattr(self, "picked", {}).get(field, "").casefold() == str(value).casefold())
        chip.refresh_icon()
        flow.addWidget(chip)
        return chip

    def add_name(self):
        """«+»: a new name for the list, chosen for this fragment at once."""
        self.timer.stop()  # the card stays while the name is typed
        cut = self.cut
        name = self.host.note_panel.add_name_to(lambda value: self.choose(cut, value), self.host)
        if self.isVisible():
            self.restart()
        return name

    def choose(self, cut, name):
        self.picked["athlete"] = name
        self.host.quick_note(cut, "athlete", name)

    def pick(self, field, value, chip):
        """Write one field of the new fragment's note; the panel saves it."""
        self.picked[field] = value if chip.isChecked() else ""
        for flow in (self.tricks, self.people, self.grades):
            for index in range(flow.count()):
                other = flow.itemAt(index).widget()
                if other is not chip and getattr(other, "field", None) == field:
                    other.setChecked(False)
                    other.refresh_icon()
        self.host.quick_note(self.cut, field, value if chip.isChecked() else "")
        self.restart()

    def restart(self):
        self.timer.start(CARD_SECONDS * 1000)

    def expire(self):
        if self.hovered():
            self.restart()  # stays while it is used
            return
        self.dismiss()

    def dismiss(self):
        self.timer.stop()
        if self.isVisible():
            self.hide()
            self.closed.emit()

    def open_note(self):
        cut = self.cut
        self.dismiss()
        self.host.open_note_for(cut)

    def place(self, area: QRect, bar_visible):
        width = min(800, area.width() - 80)
        self.setFixedWidth(width)
        layout = self.layout()
        # The chip rows wrap: ask the layout for the height at this width (adjustSize ignores wrapping).
        height = layout.totalHeightForWidth(width) if layout.hasHeightForWidth() else layout.totalSizeHint().height()
        self.setFixedHeight(height)
        bottom = area.bottom() - (BAR_HEIGHT if bar_visible else 0) - 32
        self.move(QPoint(area.left() + (area.width() - width) // 2, bottom - self.height()))
