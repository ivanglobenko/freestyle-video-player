"""Video-only fullscreen without reparenting the native playback surface."""

from freestyle_video_player.application.i18n import tr

import sys
import time

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QDockWidget

from freestyle_video_player.ui.localized_widgets import QDockWidget


FULLSCREEN_ANIMATION_S = 1.0


def animated_fullscreen():
    return sys.platform == "darwin" and QGuiApplication.platformName() == "cocoa"


class FullscreenWindowMixin:
    def setup_fullscreen(self):
        self._fullscreen_video = False
        self._fullscreen_saved = None
        self._recording_osd = None
        self._video_click = None
        self._fullscreen_changed_at = None
        self._fullscreen_toggle_pending = False
        self._fullscreen_log = []  # the last changes, for a probe failure on macOS

    def video_double_click(self, origin):
        now = time.monotonic()
        previous = self._video_click
        if previous and previous[1] != origin and now - previous[0] < .25:
            return  # Some embedded surfaces deliver both Qt and mpv messages.
        self._video_click = (now, origin)
        self.toggle_fullscreen()

    def note_fullscreen(self, what):
        log = getattr(self, "_fullscreen_log", None)
        if log is not None:
            log.append((round(time.monotonic(), 2), what, self.isFullScreen()))
            del log[:-12]

    def toggle_fullscreen(self):
        # Cocoa animates the fullscreen change and silently ignores a second
        # change during the animation ("not in fullscreen state"), leaving Qt
        # convinced that the window is still fullscreen. Defer such a toggle.
        if animated_fullscreen() and self._fullscreen_changed_at is not None:
            wait = self._fullscreen_changed_at + FULLSCREEN_ANIMATION_S - time.monotonic()
            if wait > 0:
                if not self._fullscreen_toggle_pending:
                    self.note_fullscreen("deferred")
                    self._fullscreen_toggle_pending = True
                    QTimer.singleShot(round(wait * 1000) + 1, self._deferred_fullscreen_toggle)
                return
        self._fullscreen_changed_at = time.monotonic()
        wanted = not self.isFullScreen()
        self.note_fullscreen("enter" if wanted else "leave")
        if not wanted:
            self.showMaximized() if self._was_maximized else self.showNormal()
        else:
            self._was_maximized = self.isMaximized()
            self.set_video_only(True)
            self.showFullScreen()
            self.refresh_recording_osd()
        if animated_fullscreen():
            # A slow machine may still be animating after FULLSCREEN_ANIMATION_S: Cocoa then drops
            # the change. Check once the animation is surely over and ask again if it was dropped.
            self._fullscreen_wanted = wanted
            self._fullscreen_retries = getattr(self, "_fullscreen_retries", 0)
            QTimer.singleShot(round(FULLSCREEN_ANIMATION_S * 1500), self._check_fullscreen_change)

    def _check_fullscreen_change(self):
        wanted = getattr(self, "_fullscreen_wanted", None)
        if wanted is None or self._fullscreen_toggle_pending:
            return
        if self.isFullScreen() == wanted or self._fullscreen_retries >= 6:
            self.note_fullscreen("done" if self.isFullScreen() == wanted else "gave up")
            self._fullscreen_wanted, self._fullscreen_retries = None, 0
            return
        self._fullscreen_retries += 1
        self.note_fullscreen("retry")
        self._fullscreen_changed_at = None  # the animation is over: change now
        self.toggle_fullscreen()

    def _deferred_fullscreen_toggle(self):
        self._fullscreen_toggle_pending = False
        self._fullscreen_log = []  # the last changes, for a probe failure on macOS
        self._fullscreen_retries = 0
        self.toggle_fullscreen()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, "video_screen"):
            fullscreen = self.isFullScreen()
            if fullscreen and not self._fullscreen_video:
                self._was_maximized = bool(event.oldState() & Qt.WindowState.WindowMaximized)
            self.set_video_only(fullscreen)

    def set_video_only(self, enabled):
        if enabled == self._fullscreen_video:
            return
        if enabled and getattr(self, "_onboarding_dialog", None):
            self._onboarding_dialog.reject()
        self._fullscreen_video = enabled
        layout = self.centralWidget().layout()
        screen_layout = self.video_screen.layout()
        if enabled:
            chrome = [layout.itemAt(i).widget() for i in range(layout.count())
                      if layout.itemAt(i).widget() is not self.video_screen]
            chrome += [self.menuBar(), self.statusBar(), *self.findChildren(QDockWidget)]
            self._fullscreen_saved = {
                "widgets": [(widget, widget.isHidden()) for widget in chrome],
                "margins": layout.contentsMargins(), "spacing": layout.spacing(),
                "screen_margins": screen_layout.contentsMargins(),
                "screen_style": self.video_screen.styleSheet(), "docks": self.saveState(),
                "focus": self.focusWidget(), "cursor": self.surface.cursor(),
                "explicit_cursor": self.surface.testAttribute(Qt.WidgetAttribute.WA_SetCursor),
            }
            for widget in chrome:
                widget.hide()
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(0)
            screen_layout.setContentsMargins(0, 0, 0, 0)
            self.video_screen.setStyleSheet("QFrame#screen {background:black; border:none; border-radius:0;}")
            self.surface.setCursor(Qt.CursorShape.BlankCursor)
            self.surface.setFocus(Qt.FocusReason.OtherFocusReason)
        else:
            saved, self._fullscreen_saved = self._fullscreen_saved, None
            layout.setContentsMargins(saved["margins"])
            layout.setSpacing(saved["spacing"])
            screen_layout.setContentsMargins(saved["screen_margins"])
            self.video_screen.setStyleSheet(saved["screen_style"])
            self.restoreState(saved["docks"])
            for widget, hidden in saved["widgets"]:
                widget.setVisible(not hidden)
            if saved["explicit_cursor"]:
                self.surface.setCursor(saved["cursor"])
            else:
                self.surface.unsetCursor()
            focus = saved["focus"]
            if focus and focus.isVisible() and focus.isEnabled():
                focus.setFocus(Qt.FocusReason.OtherFocusReason)
        if not enabled or self.isFullScreen():
            self.refresh_recording_osd()

    def recording_status(self):
        if not self._fullscreen_video:
            return ""
        lines = []
        if self.clip_feature and self.clip_feature.draft_intent is not None:
            lines.append(tr("● Идёт запись фрагмента"))
        if self.voice:
            if self.voice.state == "recording":
                lines.append(tr("● Идёт запись аудио"))
            elif self.voice.busy:
                lines.append(tr("Подготовка микрофона…") if self.voice.state in ("preparing", "starting")
                             else tr("Сохранение аудио…"))
            elif self.voice.unsaved_audio:
                lines.append(tr("Аудио не сохранено"))
        return "\n".join(lines)

    def refresh_recording_osd(self):
        if not self.backend or not self.controller:
            return
        text = self.recording_status()
        if not text and self._recording_osd is None:
            return
        key = (id(self.backend), self.controller.state.generation, text)
        if key == self._recording_osd:
            return
        try:
            self.backend.set_recording_status(text, self.controller.state.generation)
            self._recording_osd = key if text else None
        except (RuntimeError, OSError) as error:
            # Restore visible controls if this backend cannot show the indicator.
            self._recording_osd = None
            if self.isFullScreen():
                self.toggle_fullscreen()
            self.statusBar().showMessage(tr('Не удалось показать индикатор записи: {v0}').format(v0=error))
