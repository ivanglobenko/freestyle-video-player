"""Persistent native video parents: side by side, or fullscreen with PiP."""

from PySide6.QtCore import QEvent, QPoint, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QStackedLayout, QStackedWidget, QVBoxLayout

from freestyle_video_player.application.i18n import tr
from freestyle_video_player.ui.localized_widgets import QFrame, QLabel, QWidget
from freestyle_video_player.ui.video_surface import focus_video_surface, make_video_surface


class DragLabel(QLabel):
    dragged = Signal(object)
    finished = Signal()

    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self.start = None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.start = event.globalPosition().toPoint()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.start is not None and event.buttons() & Qt.MouseButton.LeftButton:
            point = event.globalPosition().toPoint()
            self.dragged.emit(point - self.start)
            self.start = point
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.start is not None:
            self.start = None
            self.finished.emit()
            event.accept()
        else:
            super().mouseReleaseEvent(event)


class CameraCard(QFrame):
    def __init__(self, camera, parent, composite=True):
        super().__init__(parent)
        self.setStyleSheet("CameraCard {background:#090d12; border:1px solid #344456;}")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        self.title = DragLabel(tr("Камера {v0}").format(v0=camera + 1))
        self.title.setFixedHeight(25)
        self.title.setMinimumWidth(0)
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        layout.addWidget(self.title)
        self.pages = QStackedWidget()
        self.empty = QLabel(tr("Добавьте записи камеры"))
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        self.empty.setStyleSheet("background:#090d12;")
        self.surface = make_video_surface(composite=composite)
        self.surface.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        if not hasattr(self.surface, "attach_player"):
            self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
            self.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors)
        self.pages.addWidget(self.empty)
        self.pages.addWidget(self.surface)
        if getattr(self.surface, "uses_opengl", False):
            # Keep GL widgets in the visible hierarchy from the first show.
            # Qt 6.4+ can recreate a raster top-level window when its first
            # visible GL widget is added later, invalidating render contexts.
            self.pages.layout().setStackingMode(QStackedLayout.StackingMode.StackAll)
        layout.addWidget(self.pages, 1)
        self.footer = QWidget()
        footer = QHBoxLayout(self.footer)
        footer.setContentsMargins(0, 0, 0, 0)
        footer.addStretch()
        self.grip = DragLabel("◢")
        self.grip.setFixedSize(18, 18)
        self.grip.setCursor(Qt.CursorShape.SizeFDiagCursor)
        self.grip.setToolTip(tr("Потяните для изменения размера второго видео"))
        footer.addWidget(self.grip)
        layout.addWidget(self.footer)
        self.footer.hide()

    def display(self, present, text):
        index = 1 if present else 0
        if self.pages.currentIndex() != index:
            self.pages.setCurrentIndex(index)
        if not present and self.empty.text() != str(text):
            self.empty.setText(text)

class MulticamStage(QWidget):
    double_clicked = Signal()
    pip_changed = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(400, 220)
        self.cards = [CameraCard(index, self) for index in range(2)]
        self.fullscreen = False
        self.primary = 0
        self.secondary_visible = True
        self.pip = {"x": 1., "y": 0., "width": .28}
        self.setStyleSheet("MulticamStage {background:black;}")
        self.connect_cards()
        self.layout_cards()

    def connect_cards(self):
        for index, card in enumerate(self.cards):
            card.title.dragged.connect(lambda delta, camera=index: self.drag(camera, delta))
            card.grip.dragged.connect(lambda delta, camera=index: self.resize_pip(camera, delta))
            card.title.finished.connect(lambda: self.pip_changed.emit(dict(self.pip)))
            card.grip.finished.connect(lambda: self.pip_changed.emit(dict(self.pip)))
            card.title.setToolTip(tr("В полном экране перетащите заголовок второго видео"))
            card.surface.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            focus_video_surface(watched)
        if event.type() == QEvent.Type.MouseButtonDblClick and event.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit()
            return True
        return super().eventFilter(watched, event)

    def configure(self, primary, pip, fullscreen=None, secondary_visible=None):
        self.primary, self.pip = primary, dict(pip)
        if secondary_visible is not None:
            self.secondary_visible = secondary_visible
        if fullscreen is not None:
            self.fullscreen = fullscreen
        self.layout_cards()

    def replace_surfaces(self, native_single=False):
        # Recreate the parents too: a native HWND parent must not remain above
        # the Qt-composited PiP after switching back to the compatible output.
        for card in self.cards:
            card.hide()
            card.deleteLater()
        self.cards = [CameraCard(camera, self, composite=not (native_single and camera == self.primary))
                      for camera in range(2)]
        self.connect_cards()
        self.layout_cards()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.layout_cards()

    def layout_cards(self):
        if not hasattr(self, "cards"):
            return
        width, height = self.width(), self.height()
        for index, card in enumerate(self.cards):
            card.setVisible(self.secondary_visible or index == self.primary)
            card.footer.setVisible(self.fullscreen and index != self.primary)
            card.title.setVisible(not self.fullscreen or index != self.primary)
            card.title.setCursor(Qt.CursorShape.SizeAllCursor if self.fullscreen and index != self.primary else Qt.CursorShape.ArrowCursor)
        if not self.secondary_visible:
            self.cards[self.primary].setGeometry(0, 0, width, height)
        elif self.fullscreen:
            self.cards[self.primary].setGeometry(0, 0, width, height)
            self.cards[self.primary].lower()
            pip_width = min(width, max(120, round(width * self.pip["width"])))
            pip_height = min(height, round(pip_width * 9 / 16) + 45)
            self.cards[1 - self.primary].setGeometry(round((width - pip_width) * self.pip["x"]),
                round((height - pip_height) * self.pip["y"]), pip_width, pip_height)
            self.cards[1 - self.primary].raise_()
        else:
            half = width // 2
            self.cards[0].setGeometry(0, 0, half, height)
            self.cards[1].setGeometry(half, 0, width - half, height)

    def drag(self, camera, delta):
        if not self.fullscreen or camera == self.primary:
            return
        card = self.cards[camera]
        room_x, room_y = self.width() - card.width(), self.height() - card.height()
        self.pip["x"] = min(1., max(0., (card.x() + delta.x()) / max(1, room_x)))
        self.pip["y"] = min(1., max(0., (card.y() + delta.y()) / max(1, room_y)))
        self.layout_cards()

    def resize_pip(self, camera, delta):
        if not self.fullscreen or camera == self.primary:
            return
        self.pip["width"] = min(.5, max(.15, self.pip["width"] + delta.x() / max(1, self.width())))
        self.layout_cards()
