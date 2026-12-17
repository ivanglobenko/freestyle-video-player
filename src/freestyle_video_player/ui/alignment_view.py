"""«Совместить камеры» inside the main window, around the same video stage.

The two video outputs stay where they are: only the controls around them
change. No native or OpenGL surface is moved to another window, the same two
engines are used, and leaving the view restores ordinary review.
"""

from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QButtonGroup, QGridLayout, QHBoxLayout, QSizePolicy, QSlider, QVBoxLayout

from freestyle_video_player.application.i18n import tr
from freestyle_video_player.domain.multicam import clock_text, parse_clock
from freestyle_video_player.ui import theme
from freestyle_video_player.ui.localized_widgets import QCheckBox, QLabel, QLineEdit, QPushButton, QRadioButton, QWidget

STEPS = ((-60, "−1 мин"), (-10, "−10 с"), (-1, "−1 с"), ("back", "|‹"), ("play", "Играть"),
         ("forward", "›|"), (1, "+1 с"), (10, "+10 с"), (60, "+1 мин"))


class AlignmentView(QWidget):
    """Owns the widgets above (``top``) and below (``bottom``) the stage."""

    finished = Signal(bool)  # True: apply, False: cancel
    primary_changed = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.controller = None
        self.hide()
        self.top = QWidget(parent)
        self.top.setObjectName("panel")
        self.top.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.top.setStyleSheet(theme.STYLE)
        top = QVBoxLayout(self.top)
        top.setContentsMargins(24, 16, 24, 8)
        heading = QHBoxLayout()
        titles = QVBoxLayout()
        title = QLabel(tr("Совместить камеры"))
        title.setObjectName("title")
        hint = QLabel(tr("Найдите один и тот же момент на обеих камерах"))
        hint.setObjectName("muted")
        titles.addWidget(title)
        titles.addWidget(hint)
        heading.addLayout(titles, 1)
        self.close_button = QPushButton("✕")
        self.close_button.setFixedWidth(theme.BUTTON_HEIGHT)
        self.close_button.setToolTip(tr("Закрыть без изменений (Esc)"))
        self.close_button.clicked.connect(lambda: self.finished.emit(False))
        heading.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignTop)
        top.addLayout(heading)
        cameras = QGridLayout()
        cameras.setHorizontalSpacing(24)
        self.names, self.files, self.radios = [], [], []
        self.primary_group = QButtonGroup(self.top)
        for camera in range(2):
            row = QHBoxLayout()
            name = QLabel(tr("Камера {v0}").format(v0=camera + 1))
            name.setStyleSheet("font-weight:700;")
            source = QLabel()
            source.setObjectName("muted")
            source.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            radio = QRadioButton(tr("Основная, звук с неё"))
            radio.setToolTip(tr("Основная камера: её звук слышен, по ней идёт общий отсчёт"))
            self.primary_group.addButton(radio, camera)
            row.addWidget(name)
            row.addWidget(source, 1)
            row.addWidget(radio)
            cameras.addLayout(row, 0, camera)
            self.names.append(name)
            self.files.append(source)
            self.radios.append(radio)
        self.primary_group.idClicked.connect(self.primary_changed.emit)
        top.addLayout(cameras)

        self.bottom = QWidget(parent)
        self.bottom.setObjectName("panel")
        self.bottom.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.bottom.setStyleSheet(theme.STYLE)
        bottom = QVBoxLayout(self.bottom)
        bottom.setContentsMargins(24, 8, 24, 16)
        grid = QGridLayout()
        grid.setHorizontalSpacing(24)
        self.fields, self.sliders, self.lengths, self.buttons = [], [], [], []
        for camera in range(2):
            column = QVBoxLayout()
            line = QHBoxLayout()
            field = QLineEdit()
            field.setFixedWidth(128)
            field.setMinimumHeight(theme.BUTTON_HEIGHT)
            field.setToolTip(tr("Время камеры: введите и нажмите Enter или перейдите к другому полю"))
            field.setAccessibleName(tr("Время камеры {v0}").format(v0=camera + 1))
            field.editingFinished.connect(lambda index=camera: self.enter_time(index))
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setAccessibleName(tr('Шкала совмещения камеры {v0}').format(v0=camera + 1))
            slider.setPageStep(60000)
            slider.setSingleStep(1000)
            slider.valueChanged.connect(lambda value, index=camera: self.scrub(index, value))
            slider.sliderReleased.connect(self.flush_scrubs)
            length = QLabel()
            length.setObjectName("muted")
            line.addWidget(field)
            line.addWidget(slider, 1)
            line.addWidget(length)
            column.addLayout(line)
            row = QHBoxLayout()
            row.setSpacing(8)
            buttons = {}
            for key, label in STEPS:
                button = QPushButton(tr(label) if isinstance(key, int) or key == "play" else label)
                button.setMinimumWidth(0)
                button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
                button.setStyleSheet("padding: 0 4px;")
                button.clicked.connect(lambda checked=False, index=camera, value=key: self.press(index, value))
                row.addWidget(button)
                buttons[key] = button
            buttons["back"].setToolTip(tr("Кадр назад"))
            buttons["forward"].setToolTip(tr("Кадр вперёд"))
            buttons["play"].setObjectName("play")
            column.addLayout(row)
            grid.addLayout(column, 0, camera)
            self.fields.append(field)
            self.sliders.append(slider)
            self.lengths.append(length)
            self.buttons.append(buttons)
        bottom.addLayout(grid)
        separator = QWidget()
        separator.setFixedHeight(1)
        separator.setStyleSheet(f"background:{theme.BORDER};")
        bottom.addSpacing(8)
        bottom.addWidget(separator)
        footer = QHBoxLayout()
        self.together = QCheckBox(tr("Двигать обе камеры вместе"))
        self.together.setToolTip(tr("Перемотка, шаг и воспроизведение сдвигают обе камеры на одно и то же время"))
        self.together.toggled.connect(self.set_together)
        footer.addWidget(self.together)
        footer.addSpacing(16)
        self.shift = QLabel()
        self.shift.setObjectName("muted")
        footer.addWidget(self.shift, 1)
        self.cancel = QPushButton(tr("Отмена"))
        self.cancel.clicked.connect(lambda: self.finished.emit(False))
        self.apply = QPushButton(tr("Совместить по этим кадрам"))
        self.apply.setObjectName("primary")
        self.apply.clicked.connect(self.request_apply)
        footer.addWidget(self.cancel)
        footer.addWidget(self.apply)
        bottom.addLayout(footer)

        self.scrub_timer = QTimer(self)
        self.scrub_timer.setSingleShot(True)
        self.scrub_timer.setInterval(120)
        self.scrub_timer.timeout.connect(self.flush_scrubs)
        self._scrubs = {}
        self.message = ""
        self.top.hide()
        self.bottom.hide()

    # Life cycle -------------------------------------------------------

    def start(self, controller, primary):
        self.controller = controller
        self._scrubs.clear()
        self.message = ""
        self.together.blockSignals(True)
        self.together.setChecked(False)
        self.together.blockSignals(False)
        controller.together = False
        self.radios[primary].setChecked(True)
        for camera in range(2):
            limit = controller.align_limit(camera)
            slider = self.sliders[camera]
            slider.blockSignals(True)
            slider.setRange(0, max(0, round(float(limit) * 1000)))
            slider.blockSignals(False)
            self.lengths[camera].setText(clock_text(limit + _frame(controller, camera)))
            self.fields[camera].clear()
        self.top.show()
        self.bottom.show()
        self.refresh()
        self.fields[0].setFocus()

    def stop(self):
        self.scrub_timer.stop()
        self._scrubs.clear()
        self.top.hide()
        self.bottom.hide()
        self.controller = None

    @property
    def active(self):
        return self.controller is not None

    def primary(self):
        return max(0, self.primary_group.checkedId())

    # Input ------------------------------------------------------------

    def set_together(self, value):
        if self.controller:
            self.controller.together = bool(value)

    def press(self, camera, key):
        if not self.controller:
            return
        self.flush_scrubs()
        if key == "play":
            self.controller.toggle_preview(camera)
        elif key in ("back", "forward"):
            self.controller.step_preview(camera, -1 if key == "back" else 1)
        else:
            self.controller.jump(camera, key)
        self.refresh()

    def enter_time(self, camera):
        if not self.controller:
            return
        field = self.fields[camera]
        text = field.text().strip()
        if not text or text == getattr(field, "shown", None):
            return
        try:
            value = parse_clock(text)
        except ValueError as error:
            self.message = str(error)
            return
        self._scrubs.pop(camera, None)
        self.message = ""
        self.controller.preview(camera, min(max(value, 0), self.controller.align_limit(camera)))
        field.shown = None
        self.refresh()

    def scrub(self, camera, value):
        self.fields[camera].setText(clock_text(value / 1000, True))
        self._scrubs[camera] = value / 1000
        self.scrub_timer.start()

    def flush_scrubs(self):
        self.scrub_timer.stop()
        pending, self._scrubs = self._scrubs, {}
        if not self.controller:
            return
        for camera, elapsed in pending.items():
            self.controller.preview(camera, elapsed)

    def request_apply(self):
        self.flush_scrubs()
        self.finished.emit(True)

    # Display ----------------------------------------------------------

    def refresh(self):
        controller = self.controller
        if not controller:
            return
        for camera in range(2):
            at = controller.align_elapsed(camera)
            slider = self.sliders[camera]
            if at is not None and camera not in self._scrubs and not slider.isSliderDown():
                slider.blockSignals(True)
                slider.setValue(round(at * 1000))
                slider.blockSignals(False)
            field = self.fields[camera]
            if at is not None and camera not in self._scrubs and not field.hasFocus():
                text = clock_text(at, True)
                if field.text() != text:
                    field.setText(text)
                field.shown = text
            target = controller._preview[camera]
            parts = controller.project["tracks"][camera]["parts"]
            if target is not None:
                name = Path(parts[target[0]]["path"]).name
                if len(parts) > 1:
                    name += " · " + str(tr("часть {v0} из {v1}").format(v0=target[0] + 1, v1=len(parts)))
                if self.files[camera].text() != name:
                    self.files[camera].setText(name)
            playing = controller.preview_playing(camera)
            self.buttons[camera]["play"].setText(tr("Пауза") if playing else tr("Играть"))
        shift = controller.shift_value()
        text = tr("Сдвиг камеры 2: {v0}").format(v0=clock_text(shift, True) if shift is not None else "—")
        if self.message:
            text += " · " + self.message
        self.shift.setText(text)
        self.apply.setEnabled(not self._scrubs and controller.alignment_ready())


def _frame(controller, camera):
    from freestyle_video_player.domain.multicam import frame_length
    return frame_length(controller.project["tracks"][camera]["parts"][-1])
