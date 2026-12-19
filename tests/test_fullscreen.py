import pytest

from freestyle_video_player.application.player import PlayerEvent
from test_clip_ui import finish, pump


@pytest.mark.qt
@pytest.mark.parametrize("maximized", [False, True])
def test_video_only_fullscreen_keeps_transport_focus_and_restores_window(qapp, fake_player, tmp_path, maximized):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from freestyle_video_player.ui.window import PlayerWindow

    window = PlayerWindow(tmp_path, show_onboarding=False, backend_factory=lambda *a, **kw: fake_player, enable_clips=False, unified=False)
    window.showMaximized() if maximized else window.show()
    try:
        window.open_media("sample.mp4")
        fake_player.ready()
        window._tick()
        qapp.processEvents()
        layout = window.centralWidget().layout()
        widgets = [layout.itemAt(i).widget() for i in range(layout.count())]
        before = [(widget, widget.isHidden()) for widget in widgets]
        margins = layout.contentsMargins()
        native_id = int(window.surface.winId())
        geometry = window.geometry()
        window.speed.setFocus()
        QTest.keyClick(window.speed, Qt.Key.Key_F11)
        qapp.processEvents()
        assert window.isFullScreen() and window._fullscreen_video
        assert window.menuBar().isHidden() and window.statusBar().isHidden()
        assert [widget for widget in widgets if not widget.isHidden()] == [window.video_screen]
        assert layout.contentsMargins().isNull()
        assert window.surface.geometry().size() == window.centralWidget().size()
        assert window.surface.hasFocus()
        assert window.surface.cursor().shape() == Qt.CursorShape.BlankCursor
        assert int(window.surface.winId()) == native_id
        QTest.keyClick(window.surface, Qt.Key.Key_Space)
        assert window.controller.state.desired_playing
        QTest.keyClick(window.surface, Qt.Key.Key_Right)
        assert fake_player.calls[-1] == ("command", 1, ("seek", "3.000000000", "absolute+exact"))
        QTest.keyClick(window.surface, Qt.Key.Key_Escape)
        qapp.processEvents()
        assert not window.isFullScreen() and not window._fullscreen_video
        assert window.isMaximized() == maximized
        if not maximized:
            assert window.geometry() == geometry
        assert [(widget, widget.isHidden()) for widget in widgets] == before
        assert layout.contentsMargins() == margins
        assert not window.menuBar().isHidden() and not window.statusBar().isHidden()
        assert window.surface.cursor().shape() != Qt.CursorShape.BlankCursor
        assert window.controller.state.generation == 1 and window.controller.state.desired_playing
        assert len([call for call in fake_player.calls if call[0] == "load"]) == 1
        assert int(window.surface.winId()) == native_id
    finally:
        window.close()
        qapp.processEvents()


@pytest.mark.qt
def test_fullscreen_clip_and_audio_indicators_follow_committed_capture_and_shortcuts(qapp, authored_media, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from freestyle_video_player.application.worker_service import WorkerService
    from freestyle_video_player.ui.window import PlayerWindow
    from freestyle_video_player.workers.voice import voice_main
    from test_playlist_voice import microphone_fixture

    from conftest import FakePlayer
    from test_multicam_ui import settle

    microphone, _ = microphone_fixture(tmp_path)
    window = PlayerWindow(tmp_path / "profile", show_onboarding=False, backend_factory=lambda *a, **kw: FakePlayer(),
                          capture_factory=lambda: WorkerService(voice_main, {"input_wave": str(microphone), "pace": .2}))
    window.show()
    try:
        pump(qapp, window, lambda: window._multicam_window and not window._multicam_window.pending)
        review = window._multicam_window
        window.open_videos([authored_media / "vfr_lossless.mkv"])
        pump(qapp, window, lambda: review.project and review._native_single and not review.pending)
        settle(review.controller, review.ports)
        assert review.cuts.isVisible()
        window.toggle_fullscreen()
        qapp.processEvents()
        assert not review.cuts.isVisible()  # the card strip sits in the hidden fragment panel
        review.seek(.6)
        settle(review.controller, review.ports)
        surface = review.stage.cards[0].surface
        window.activateWindow()
        surface.setFocus()
        pump(qapp, window, lambda: review.can_mark() and window.isActiveWindow())
        QTest.keyClick(surface, Qt.Key.Key_I)
        assert review.draft is not None, (surface.isVisible(), window.focusWidget(), review.isVisible())
        pump(qapp, window, lambda: review.can_mark() and review._osd.get(0, (0, ""))[1] == "● Идёт запись фрагмента")
        review.seek(2)
        settle(review.controller, review.ports)
        QTest.keyClick(surface, Qt.Key.Key_Space)
        assert review.controller.playing
        QTest.keyClick(surface, Qt.Key.Key_O)
        pump(qapp, window, lambda: window.voice.state == "recording" and review._osd[0][1] == "● Идёт запись аудио")
        QTest.keyClick(surface, Qt.Key.Key_F8)
        pump(qapp, window, lambda: not window.voice.busy and not window.voice.requests and not review._osd[0][1]
             and (review.project["cuts"][0]["clip"].get("note") or {}).get("capture_state") == "ready")
        assert review.controller.playing and window.isFullScreen()
        note = review.project["cuts"][0]["clip"]["note"]
        assert (window.clip_feature.root / "assets/audio" / note["id"] / "original.wav").is_file()
        QTest.keyClick(surface, Qt.Key.Key_V)
        pump(qapp, window, lambda: window.voice.state == "recording" and review._osd[0][1] == "● Идёт запись аудио")
        QTest.keyClick(surface, Qt.Key.Key_F8, Qt.KeyboardModifier.ShiftModifier)
        pump(qapp, window, lambda: not window.voice.busy and not window.voice.requests and not review._osd[0][1])
        assert not review.controller.playing and window.isFullScreen()
        QTest.keyClick(surface, Qt.Key.Key_Escape)
        qapp.processEvents()
        assert not window.isFullScreen() and review.cuts.isVisible() and window.clip_dock.isHidden()
    finally:
        finish(qapp, window)


@pytest.mark.qt
def test_fullscreen_external_exit_and_osd_error_restore_visible_controls(qapp, fake_player, tmp_path):
    from freestyle_video_player.ui.window import PlayerWindow
    window = PlayerWindow(tmp_path, show_onboarding=False, backend_factory=lambda *a, **kw: fake_player, enable_clips=False, unified=False)
    window.show()
    try:
        window.open_media("sample.mp4")
        fake_player.ready()
        window._tick()
        window.showFullScreen()
        qapp.processEvents()
        assert window._fullscreen_video and window.menuBar().isHidden()
        window.showNormal()
        qapp.processEvents()
        assert not window._fullscreen_video and not window.menuBar().isHidden()
        window.toggle_fullscreen()
        fake_player.events.append(PlayerEvent("command_error", 1, {"kind": "recording_status", "message": "OSD unavailable"}))
        window._tick()
        qapp.processEvents()
        assert not window._fullscreen_video and not window.statusBar().isHidden()
        assert window.statusBar().currentMessage() == "OSD unavailable"
    finally:
        window.close()
        qapp.processEvents()


@pytest.mark.qt
def test_macos_toggle_during_fullscreen_animation_is_deferred_not_lost(qapp, fake_player, tmp_path, monkeypatch):
    import time
    from freestyle_video_player.ui import fullscreen
    from freestyle_video_player.ui.window import PlayerWindow

    monkeypatch.setattr(fullscreen, "FULLSCREEN_ANIMATION_S", .2)
    monkeypatch.setattr(fullscreen, "FULLSCREEN_SETTLE_S", .2)
    monkeypatch.setattr(fullscreen, "animated_fullscreen", lambda: True)
    window = PlayerWindow(tmp_path, show_onboarding=False, backend_factory=lambda *a, **kw: fake_player, enable_clips=False, unified=False)
    window.show()
    try:
        window.toggle_fullscreen()
        assert window.isFullScreen()
        window.video_double_click("qt")
        window.video_double_click("qt")
        assert window.isFullScreen() and window._fullscreen_toggle_pending
        deadline = time.monotonic() + 3
        while window.isFullScreen() and time.monotonic() < deadline:
            qapp.processEvents()
        assert not window.isFullScreen() and not window._fullscreen_toggle_pending
    finally:
        window.close()


@pytest.mark.qt
def test_macos_fullscreen_change_dropped_by_a_slow_animation_is_asked_again(qapp, fake_player, tmp_path, monkeypatch):
    import time
    from freestyle_video_player.ui import fullscreen
    from freestyle_video_player.ui.window import PlayerWindow

    monkeypatch.setattr(fullscreen, "FULLSCREEN_ANIMATION_S", .2)
    monkeypatch.setattr(fullscreen, "FULLSCREEN_SETTLE_S", .2)
    monkeypatch.setattr(fullscreen, "animated_fullscreen", lambda: True)
    window = PlayerWindow(tmp_path, show_onboarding=False, backend_factory=lambda *a, **kw: fake_player, enable_clips=False, unified=False)
    window.show()
    try:
        window.toggle_fullscreen()
        assert window.isFullScreen()
        deadline = time.monotonic() + 3
        while window._fullscreen_wanted is not None and time.monotonic() < deadline:
            qapp.processEvents()
        assert window.isFullScreen() and window._fullscreen_wanted is None
        dropped = []
        original = window.showNormal
        # Cocoa still animates and silently ignores the first request to leave.
        window.showNormal = lambda: dropped.append(1) if not dropped else original()
        window.video_double_click("qt")
        assert dropped and window.isFullScreen()
        deadline = time.monotonic() + 3
        while window.isFullScreen() and time.monotonic() < deadline:
            qapp.processEvents()
        assert not window.isFullScreen()
        deadline = time.monotonic() + .5
        while time.monotonic() < deadline:  # no further toggles once the change happened
            qapp.processEvents()
        assert not window.isFullScreen() and window._fullscreen_wanted is None
    finally:
        window.close()


@pytest.mark.qt
def test_macos_fullscreen_that_slips_back_before_settling_is_asked_again(qapp, fake_player, tmp_path, monkeypatch):
    """CI log: entered, left with Esc, and a late Cocoa animation made the window fullscreen again."""
    import time
    from freestyle_video_player.ui import fullscreen
    from freestyle_video_player.ui.window import PlayerWindow

    monkeypatch.setattr(fullscreen, "FULLSCREEN_ANIMATION_S", .2)
    monkeypatch.setattr(fullscreen, "FULLSCREEN_SETTLE_S", .3)
    monkeypatch.setattr(fullscreen, "animated_fullscreen", lambda: True)
    window = PlayerWindow(tmp_path, show_onboarding=False, backend_factory=lambda *a, **kw: fake_player, enable_clips=False, unified=False)
    window.show()
    try:
        window.toggle_fullscreen()
        assert window.isFullScreen()
        window.toggle_fullscreen()  # Esc during the animation waits for it
        assert window.isFullScreen() and window._fullscreen_toggle_pending
        deadline = time.monotonic() + 3
        while window.isFullScreen() and time.monotonic() < deadline:
            qapp.processEvents()
        assert not window.isFullScreen() and window._fullscreen_wanted is False
        window.showFullScreen()  # the late animation, not asked for by the app
        deadline = time.monotonic() + 3
        while (window.isFullScreen() or window._fullscreen_wanted is not None) and time.monotonic() < deadline:
            qapp.processEvents()
        assert not window.isFullScreen() and window._fullscreen_wanted is None
        window.toggle_fullscreen()  # the next F11 enters, as asked
        assert window.isFullScreen()
    finally:
        window.close()
