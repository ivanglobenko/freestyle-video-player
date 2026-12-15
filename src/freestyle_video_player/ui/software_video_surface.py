"""CPU preview with bounded resolution/FPS, cached paints and coalesced wakeups."""

from math import ceil
from threading import Lock
from time import monotonic

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QWidget

from freestyle_video_player.adapters.mpv_software import SoftwareRenderer


def preview_size(width, height, maximum=(1280, 720)):
    scale = min(1., maximum[0] / max(1, width), maximum[1] / max(1, height))
    return max(1, round(width * scale)), max(1, round(height * scale))


class SoftwareVideoSurface(QWidget):
    frame_requested = Signal()
    render_error = Signal(str)
    backend_options = {"software_rendering": True}

    def __init__(self, maximum=(1280, 720), fps=30):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.maximum, self.interval = maximum, 1 / fps
        self.renderer = self.player = self.frame = None
        self.image = QImage()
        self._lock = Lock()
        self._wake_queued = self._dirty = False
        self._last_render = 0.
        self._closing = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.update)
        self.frame_requested.connect(self.request_update, Qt.ConnectionType.QueuedConnection)

    def attach_player(self, player):
        self.player = player
        player._render_cleanup = self.cleanup
        try:
            self.renderer = SoftwareRenderer(player, self.notify_frame)
            player.render_initialized()
            self._dirty = True
            self.update()
        except (RuntimeError, OSError, AttributeError, TypeError) as error:
            self.render_error.emit(str(error))

    def notify_frame(self):
        # libmpv may notify on a native thread. Keep at most one Qt wakeup
        # queued; normal widget repaint requests use the cached image.
        with self._lock:
            if self._closing or self._wake_queued:
                return
            self._wake_queued = True
        self.frame_requested.emit()

    def request_update(self):
        with self._lock:
            self._wake_queued = False
        if self._closing:
            return
        self._dirty = True
        delay = self.interval - (monotonic() - self._last_render)
        if delay > 0:
            if not self.timer.isActive():
                self.timer.start(max(1, ceil(delay * 1000)))
        else:
            self.update()

    def paintEvent(self, event):
        size = preview_size(round(self.width() * self.devicePixelRatioF()),
                            round(self.height() * self.devicePixelRatioF()), self.maximum)
        resize = self.frame is None or size != (self.frame.width, self.frame.height)
        if self.renderer is not None and (resize or self._dirty and monotonic() - self._last_render >= self.interval):
            self._dirty = False
            try:
                frame = self.renderer.render(*size)
                # Keep the aligned storage alive with the image. No per-frame
                # QImage.copy(), Python pixel conversion or second RGB buffer.
                image = QImage(frame.pixels, frame.width, frame.height, frame.stride, QImage.Format.Format_RGB32)
                self.frame, self.image = frame, image
                self._last_render = monotonic()
            except (RuntimeError, ValueError, TypeError) as error:
                self.render_error.emit(str(error))
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.GlobalColor.black)
        if not self.image.isNull():
            painter.drawImage(self.rect(), self.image)
        painter.end()
        if self._dirty and self.isVisible() and not self.timer.isActive():
            delay = self.interval - (monotonic() - self._last_render)
            self.timer.start(max(1, ceil(delay * 1000)))

    def performance_metrics(self):
        return {"renderer": "software", "max_fps": 1 / self.interval,
                **(self.renderer.metrics() if self.renderer else {})}

    def cleanup(self):
        with self._lock:
            self._closing = True
        self.timer.stop()
        if self.renderer is not None:
            self.renderer.close()
            self.renderer = None
        self.image, self.frame = QImage(), None
        if self.player is not None:
            self.player._render_ready = False
