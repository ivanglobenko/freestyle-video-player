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
def test_fullscreen_clip_and_audio_indicators_follow_committed_capture_and_shortcuts(qapp, fake_player, authored_media, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from freestyle_video_player.application.worker_service import WorkerService
    from freestyle_video_player.ui.window import PlayerWindow
    from freestyle_video_player.workers.voice import voice_main
    from test_playlist_voice import microphone_fixture

    microphone, _ = microphone_fixture(tmp_path)
    window = PlayerWindow(tmp_path / "profile", show_onboarding=False, backend_factory=lambda *a, **kw: fake_player,
                          capture_factory=lambda: WorkerService(voice_main, {"input_wave": str(microphone), "pace": .2}), unified=False)
    window.show()
    try:
        window.open_media(authored_media / "vfr_lossless.mkv")
        fake_player.ready()
        pump(qapp, window, lambda: window.clip_feature.snapshot is not None)
        assert not window.clip_dock.isHidden()
        window.toggle_fullscreen()
        qapp.processEvents()
        assert window.clip_dock.isHidden()
        QTest.keyClick(window.surface, Qt.Key.Key_Space)
        window.controller.state.position = .6
        QTest.keyClick(window.surface, Qt.Key.Key_I)
        assert fake_player.calls[-1] == ("recording_status", 1, "● Идёт запись фрагмента")
        pump(qapp, window, lambda: not window.clip_feature.pending_user)
        window.controller.state.position = 2
        QTest.keyClick(window.surface, Qt.Key.Key_O)
        pump(qapp, window, lambda: window.voice.state == "recording")
        assert window.recording_status() == "● Идёт запись аудио"
        assert fake_player.calls[-1] == ("recording_status", 1, "● Идёт запись аудио")
        QTest.keyClick(window.surface, Qt.Key.Key_F8)
        pump(qapp, window, lambda: not window.voice.busy and not window.voice.requests and window._recording_osd is None
             and (window.clip_feature.snapshot["clips"][0].get("note") or {}).get("capture_state") == "ready")
        assert window.controller.state.desired_playing and window.isFullScreen()
        saved = window.clip_feature.snapshot["clips"][0]
        note = saved["note"]
        assert (window.clip_feature.root / "assets/audio" / note["id"] / "original.wav").is_file()
        QTest.keyClick(window.surface, Qt.Key.Key_V)
        pump(qapp, window, lambda: window.voice.state == "recording")
        assert window.recording_status() == "● Идёт запись аудио"
        QTest.keyClick(window.surface, Qt.Key.Key_F8, Qt.KeyboardModifier.ShiftModifier)
        pump(qapp, window, lambda: not window.voice.busy and not window.voice.requests and window._recording_osd is None)
        assert not window.controller.state.desired_playing
        assert window.isFullScreen()
        QTest.keyClick(window.surface, Qt.Key.Key_Escape)
        qapp.processEvents()
        assert not window.isFullScreen() and not window.clip_dock.isHidden()
        window.clip_dock.hide()
        window.toggle_fullscreen()
        window.toggle_fullscreen()
        qapp.processEvents()
        assert window.clip_dock.isHidden()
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
