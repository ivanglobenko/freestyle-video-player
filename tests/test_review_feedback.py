import pytest

from test_clip_ui import finish, pump


@pytest.mark.parametrize("seconds,expected", [(0, "00:00:00"), (1000, "00:16:40"),
                                               (3600, "01:00:00"), (7385.9, "02:03:05")])
def test_analysis_duration_is_readable_without_rounding_up(seconds, expected):
    from freestyle_video_player.ui.clip_panel import duration_text
    assert duration_text(seconds) == expected


@pytest.mark.qt
def test_analysis_progress_uses_hours_minutes_seconds_in_all_languages(qapp, fake_player, tmp_path):
    from freestyle_video_player.application.i18n import language, set_language
    from freestyle_video_player.ui.window import PlayerWindow
    original = language()
    window = PlayerWindow(tmp_path, show_onboarding=False, backend_factory=lambda *a, **kw: fake_player, unified=False)
    window.show()
    try:
        for code in ("ru", "en", "es"):
            set_language(code)
            window.processing.events.append({"kind": "analysis", "value": {
                "covered_until": 1000.8, "sample_count": 500, "state": "running",
                "positive_count": 3, "unknown_count": 0, "first_positive": None}})
            window.poll_processing()
            assert "00:16:40" in window.processing_label.text()
            assert "1000" not in window.processing_label.text()
    finally:
        finish(qapp, window)
        set_language(original)


class DeviceCapture:
    """Device enumeration fixture. It never opens an audio input."""
    def __init__(self, devices):
        self.devices = devices
        self.requests, self.messages = [], []
        self.closed = False

    def request(self, message):
        self.requests.append(message)
        assert message["op"] == "devices"
        self.messages.append({"kind": "devices", "devices": list(self.devices)})

    def poll(self):
        messages, self.messages = self.messages, []
        return messages

    def close(self):
        self.closed = True


@pytest.mark.qt
def test_microphone_choices_load_on_open_and_survive_refresh_and_restart(qapp, fake_player, tmp_path):
    from freestyle_video_player.ui.window import PlayerWindow
    devices = [{"id": "01", "name": "Built-in microphone"}, {"id": "02", "name": "USB microphone"}]
    for restarted in (False, True):
        capture = DeviceCapture(list(reversed(devices)) if restarted else list(devices))
        window = PlayerWindow(tmp_path, show_onboarding=False, backend_factory=lambda *a, **kw: fake_player,
                              capture_factory=lambda: capture, unified=False)
        window.show()
        try:
            pump(qapp, window, lambda: window.clip_feature.ready)
            assert not capture.requests  # Startup does not enumerate or record.
            if restarted:
                assert window.device_combo.currentData() == "02"
            window.device_combo.showPopup()
            window.request_microphones()  # Repeated refresh shares the pending request.
            assert len(capture.requests) == 1
            pump(qapp, window, lambda: window.device_combo.count() == 3)
            window.device_combo.hidePopup()
            index = window.device_combo.findData("02")
            assert window.device_combo.itemText(index) == "USB microphone"
            if not restarted:
                window.device_combo.setCurrentIndex(index)
                window.device_combo.activated.emit(index)
                pump(qapp, window, lambda: window.voice.config["device_id"] == "02" and not window.voice.requests)
            assert window.device_combo.currentData() == "02"
            capture.devices = devices[:1]
            window.device_refresh.click()
            pump(qapp, window, lambda: "недоступен" in window.device_combo.currentText())
            assert window.device_combo.currentData() == window.voice.config["device_id"] == "02"
            assert all(request["op"] == "devices" for request in capture.requests)
        finally:
            finish(qapp, window)
        assert capture.closed


def test_device_query_timeout_does_not_stop_a_later_recording(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from freestyle_video_player.application import voice as voice_module
    now, requests, closed = [10.0], [], []
    monkeypatch.setattr(voice_module, "time", SimpleNamespace(monotonic=lambda: now[0]))
    capture = SimpleNamespace(request=requests.append, poll=lambda: [], close=lambda: closed.append(True))
    clips = SimpleNamespace(root=tmp_path, closed=False, media=None, external=lambda *args: "prepare-note")
    voice = voice_module.VoiceCoordinator(clips, lambda: capture)
    voice.config["device_id"] = "02"
    voice.devices()
    now[0] = 14
    request = voice.record("clip")
    voice.consume({"kind": "repository", "id": request, "result": {"id": "note"}})
    now[0] = 16  # Old enumeration is over five seconds old; capture is only two.
    voice.poll()
    assert not closed and voice.state == "starting" and voice.active["id"] == "note"
    assert requests[-1] == {"op": "begin", "note": {"id": "note"}, "device_id": "02"}
    voice.close()


@pytest.mark.qt
def test_video_double_click_toggles_once_and_ignores_other_widgets_and_stale_messages(qapp, fake_player, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from freestyle_video_player.application.player import PlayerEvent
    from freestyle_video_player.ui import fullscreen
    from freestyle_video_player.ui.window import PlayerWindow
    now = [10.0]
    monkeypatch.setattr(fullscreen, "time", SimpleNamespace(monotonic=lambda: now[0]))
    window = PlayerWindow(tmp_path, show_onboarding=False, enable_clips=False,
                          backend_factory=lambda *a, **kw: fake_player, unified=False)
    window.show()
    try:
        window.open_media("sample.mp4")
        fake_player.ready()
        window._tick()
        native_id = int(window.surface.winId())
        QTest.mouseDClick(window.surface, Qt.MouseButton.LeftButton)
        qapp.processEvents()
        assert window.isFullScreen()
        fake_player.events.append(PlayerEvent("video_double_click", 1))
        window._tick()
        assert window.isFullScreen()  # Same native click can reach both channels.
        now[0] = 11
        fake_player.events.append(PlayerEvent("video_double_click", 0))
        window._tick()
        assert window.isFullScreen()
        fake_player.events.append(PlayerEvent("video_double_click", 1))
        window._tick()
        qapp.processEvents()
        assert not window.isFullScreen()
        QTest.mouseDClick(window.time_label, Qt.MouseButton.LeftButton)
        QTest.mouseDClick(window.surface, Qt.MouseButton.RightButton)
        assert not window.isFullScreen()
        for second in (12, 13):
            now[0] = second
            QTest.mouseDClick(window.surface, Qt.MouseButton.LeftButton)
            qapp.processEvents()
        assert not window.isFullScreen() and not window.menuBar().isHidden()
        assert int(window.surface.winId()) == native_id
        assert len([call for call in fake_player.calls if call[0] == "load"]) == 1
    finally:
        window.close()
        qapp.processEvents()


@pytest.mark.qt
@pytest.mark.parametrize("target,next_position", [(2.0, 7.0), (4.5, None), (10.0, None)])
def test_manual_seek_resumes_cached_navigation_as_soon_as_position_is_known(qapp, fake_player, authored_media,
                                                                         tmp_path, target, next_position):
    from freestyle_video_player.application.player import Phase, PlayerEvent
    from freestyle_video_player.ui.window import PlayerWindow
    window = PlayerWindow(tmp_path, show_onboarding=False, backend_factory=lambda *a, **kw: fake_player, unified=False)
    window.show()
    try:
        window.open_media(authored_media / "vfr_lossless.mkv")
        fake_player.ready()
        pump(qapp, window, lambda: window.clip_feature.metadata and not window.processing.requests)
        state = window.controller.state
        state.position, state.duration, state.phase, state.desired_playing = .5, 10, Phase.PLAYING, True
        window.processing.analysis = {"start": 0, "covered_until": 10, "intervals": [[7, 9]],
                                      "unknown_intervals": [[4, 5]]}
        window.activity_mode.setCurrentIndex(2)
        window.voice.job = {"id": "pending-stt", "finishing": True}
        window.user_transport_changed()
        window.controller.seek(target)
        before = len([call for call in fake_player.calls if call[0] == "command"])
        window.apply_activity_navigation()
        fake_player.events.append(PlayerEvent("restarted", 1, False))
        window._tick()
        assert len([call for call in fake_player.calls if call[0] == "command"]) == before
        fake_player.events.append(PlayerEvent("property", 1, ("time-pos", target)))
        window._tick()  # No sleep/grace period, even while STT finishes.
        commands = [call for call in fake_player.calls if call[0] == "command"]
        assert len(commands) == before + (next_position is not None)
        if next_position is not None:
            assert commands[-1][2] == ("seek", f"{next_position:.9f}", "absolute+exact")
        else:
            assert "не проверен" in window.activity_status.text() or "Недостоверные" in window.activity_status.text()
    finally:
        window.voice.job = None
        finish(qapp, window)
