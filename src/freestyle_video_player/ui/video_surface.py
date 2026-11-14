"""Qt-owned rendering on Cocoa and Wayland; native embedding on Win32/X11."""

import sys

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication, QOpenGLContext
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from freestyle_video_player.adapters.mpv_render import OpenGLRenderer
from freestyle_video_player.ui.localized_widgets import QFrame


class VideoSurface(QOpenGLWidget):
    frame_requested = Signal()
    render_error = Signal(str)

    def __init__(self):
        super().__init__()
        self.renderer = self.player = None
        self.frame_requested.connect(self.update, Qt.ConnectionType.QueuedConnection)

    def attach_player(self, player):
        self.player = player
        player._render_cleanup = self.cleanup
        if self.context() is not None and self.context().isValid():
            self.makeCurrent()
            self.initialize_renderer()
            self.doneCurrent()

    def initializeGL(self):
        self.context().aboutToBeDestroyed.connect(self.cleanup)
        self.initialize_renderer()

    def initialize_renderer(self):
        if self.player is None or self.renderer is not None:
            return
        try:
            context = QOpenGLContext.currentContext()
            self.renderer = OpenGLRenderer(self.player, lambda name: int(context.getProcAddress(name)), self.frame_requested.emit)
            self.player.render_initialized()
        except (RuntimeError, OSError, AttributeError, TypeError) as error:
            self.render_error.emit(str(error))

    def paintGL(self):
        if self.renderer is not None:
            try:
                context = QOpenGLContext.currentContext()
                functions = context.functions()
                # Qt's painter/compositor can leave stencil and pixel upload
                # state behind. libmpv's interop contract requires GL defaults.
                for capability in (0x0B90, 0x0C11, 0x0BE2, 0x0B71, 0x0B44):
                    functions.glDisable(capability)
                functions.glColorMask(True, True, True, True)
                functions.glPixelStorei(0x0CF5, 4)  # GL_UNPACK_ALIGNMENT
                if not context.isOpenGLES() or context.format().majorVersion() >= 3:
                    for parameter in (0x0CF2, 0x0CF3, 0x0CF4):
                        functions.glPixelStorei(parameter, 0)
                    functions.glBindBuffer(0x88EC, 0)  # GL_PIXEL_UNPACK_BUFFER
                functions.glUseProgram(0)
                functions.glActiveTexture(0x84C0)  # GL_TEXTURE0
                scale = self.devicePixelRatioF()
                framebuffer = self.defaultFramebufferObject()
                self.renderer.render(framebuffer, round(self.width() * scale), round(self.height() * scale))
                functions.glBindFramebuffer(0x8D40, framebuffer)
            except RuntimeError as error:
                self.render_error.emit(str(error))

    def cleanup(self):
        if self.renderer is not None:
            self.makeCurrent()
            self.renderer.close()
            self.renderer = None
            self.doneCurrent()
        if self.player is not None:
            self.player._render_ready = False


def make_video_surface(composite=False):
    platform = QGuiApplication.platformName()
    if platform == "wayland" or (sys.platform == "darwin" and platform != "offscreen") or (composite and sys.platform != "win32" and platform != "offscreen"):
        return VideoSurface()
    surface = QFrame()
    surface.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
    surface.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors)
    return surface
