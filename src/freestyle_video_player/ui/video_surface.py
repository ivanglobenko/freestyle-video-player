"""Qt-owned rendering on Cocoa and Wayland; native embedding on Win32/X11."""

import os
import sys

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication, QOpenGLContext
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from freestyle_video_player.adapters.mpv_render import OpenGLRenderer
from freestyle_video_player.ui.localized_widgets import QFrame


def focus_video_surface(surface):
    surface.setFocus(Qt.FocusReason.OtherFocusReason)
    if sys.platform == 'win32' and not hasattr(surface, 'attach_player'):
        # A foreign mpv child HWND may own OS focus while Qt still considers
        # its parent focused. Explicitly return native keyboard focus to Qt.
        import ctypes as C
        from ctypes import wintypes as W
        user = C.WinDLL('user32', use_last_error=True)
        user.SetFocus.argtypes, user.SetFocus.restype = [W.HWND], W.HWND
        user.SetFocus(int(surface.winId()))


class VideoSurface(QOpenGLWidget):
    uses_opengl = True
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
    renderer = os.environ.get("FVP_MULTICAM_RENDERER", "auto") if composite else "auto"
    if composite and (renderer == "software" or
                      renderer == "auto" and sys.platform == "win32" and platform != "offscreen"):
        from freestyle_video_player.ui.software_video_surface import SoftwareVideoSurface
        return SoftwareVideoSurface()
    if platform == "wayland" or (sys.platform == "darwin" and platform != "offscreen") or (composite and sys.platform != "win32" and platform != "offscreen"):
        return VideoSurface()
    surface = QFrame()
    surface.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
    surface.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors)
    return surface
