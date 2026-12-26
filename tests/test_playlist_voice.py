from pathlib import Path
import shutil
import struct
import time
import wave

import pytest

from freestyle_video_player.application.player import PlayerEvent
from freestyle_video_player.application.worker_service import WorkerService
from freestyle_video_player.workers.playlist import playlist_main, recording
from freestyle_video_player.workers.voice import voice_main
from test_clip_ui import finish, pump


def wait_worker(worker, kind, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for event in worker.poll():
            assert event["kind"] not in ("error", "worker_error"), event
            if event["kind"] == kind:
                return event
        time.sleep(0.01)
    raise AssertionError("Worker timed out")


@pytest.fixture
def camera_files(tmp_path, authored_media):
    old, new = tmp_path / "REC2.mkv", tmp_path / "REC10.mkv"
    for path in (old, new):
        shutil.copyfile(authored_media / "vfr_lossless.mkv", path)
    import os
    os.utime(old, (100, 100))
    os.utime(new, (100, 100))
    return old, new


def test_playlist_spawn_orders_camera_files_naturally_and_deduplicates(camera_files):
    old, new = camera_files
    worker = WorkerService(playlist_main)
    try:
        worker.request({"op": "order", "token": "queue", "paths": [str(new), str(old), str(new)]})
        result = wait_worker(worker, "playlist")
        assert [item["path"] for item in result["items"]] == [str(old), str(new)]
        assert result["token"] == "queue" and not result["errors"]
    finally:
        worker.close()


def test_camera_creation_time_has_priority_over_copied_mtime(tmp_path):
    import av
    from PIL import Image

    path = tmp_path / "camera.mkv"
    with av.open(str(path), "w") as container:
        container.metadata["creation_time"] = "2020-01-02T03:04:05Z"
        stream = container.add_stream("ffv1", rate=25)
        stream.width, stream.height, stream.pix_fmt = 32, 32, "bgr0"
        frame = av.VideoFrame.from_image(Image.new("RGB", (32, 32)))
        for packet in stream.encode(frame):
            container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    value = recording(path)
    assert value["order_basis"] == "camera_creation_time"
    assert value["recorded_at"] == 1577934245


@pytest.mark.qt
def test_playlist_auto_advance_keeps_play_intent_and_persists_order(qapp, camera_files, tmp_path):
    from conftest import FakePlayer
    from test_multicam_ui import settle
    from freestyle_video_player.ui.window import PlayerWindow

    old, new = camera_files
    profile = tmp_path / "profile"
    window = PlayerWindow(profile, show_onboarding=False, backend_factory=FakePlayer)
    window.show()
    try:
        # Existing sessions can have a different creation order than the selected recordings.
        window.open_videos([new])
        pump(qapp, window, lambda: window._multicam_window and window._multicam_window.project
             and not window._multicam_window.pending)
        review = window._multicam_window
        pump(qapp, window, lambda: review._native_single and not review.pending)
        settle(review.controller, review.ports)
        window.open_videos([new, old, new])
        pump(qapp, window, lambda: review.sessions.count() == 2 and not review.pending and review._native_single)
        assert [review.sessions.itemText(i) for i in range(2)] == [old.name, new.name]
        assert review.project["name"] == old.name and review.sessions.currentIndex() == 0
        settle(review.controller, review.ports)
        review.change_speed(2)
        review.toggle_play()
        review.adjacent_session(1)
        pump(qapp, window, lambda: review.project["name"] == new.name and not review.pending)
        settle(review.controller, review.ports)
        assert review.controller.playing and review.controller.speed == 2
        review.adjacent_session(-1)
        pump(qapp, window, lambda: review.project["name"] == old.name and not review.pending)
        settle(review.controller, review.ports)
        review.tick()
        primary = review.controller.controllers[0]
        review.ports[0].events.append(PlayerEvent("property", primary.state.generation, ("eof-reached", True)))
        pump(qapp, window, lambda: review.project["name"] == new.name and not review.pending)
        settle(review.controller, review.ports)
        assert review.controller.playing and primary.state.speed == 2 and review.sessions.currentIndex() == 1
        review.toggle_play()
        review.ports[0].events.append(PlayerEvent("property", primary.state.generation, ("eof-reached", True)))
        review.tick()
        assert review.project["name"] == new.name and not review.controller.playing
    finally:
        finish(qapp, window)

    restarted = PlayerWindow(profile, show_onboarding=False, backend_factory=FakePlayer)
    restarted.show()
    try:
        pump(qapp, restarted, lambda: restarted._multicam_window and restarted._multicam_window.project
             and not restarted._multicam_window.pending)
        review = restarted._multicam_window
        assert review.project["name"] == new.name and review.sessions.currentIndex() == 1
        assert [review.sessions.itemText(i) for i in range(2)] == [old.name, new.name]
        assert not review.controller.playing
    finally:
        finish(qapp, restarted)


def microphone_fixture(tmp_path):
    import math

    path = tmp_path / "capture.wav"
    data = b"".join(struct.pack("<h", round(math.sin(i * math.tau * 440 / 16000) * 3000)) for i in range(48000))
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(16000)
        output.writeframes(data)
    return path, data


class UnresponsiveCapture:
    def __init__(self):
        self.closed = False

    def request(self, value):
        pass

    def poll(self):
        return []

    def close(self):
        self.closed = True


@pytest.mark.qt
def test_unresponsive_microphone_times_out_and_text_fallback_remains_available(qapp, fake_player, authored_media, tmp_path):
    from freestyle_video_player.ui.window import PlayerWindow

    capture = UnresponsiveCapture()
    window = PlayerWindow(tmp_path, show_onboarding=False, backend_factory=lambda *a, **kw: fake_player, capture_factory=lambda: capture, unified=False)
    window.show()
    try:
        window.open_media(authored_media / "vfr_lossless.mkv")
        fake_player.ready()
        pump(qapp, window, lambda: window.clip_feature.snapshot is not None)
        window.controller.play()
        window.controller.state.position = 2
        window.clip_action("retro")
        pump(qapp, window, lambda: window.voice.state == "starting")
        window.voice.started = time.monotonic() - 10
        # The note row can be observed first as "recording", then as "error".
        pump(qapp, window, lambda: not window.voice.busy and (window.clip_feature.snapshot["clips"][0].get("note") or {})
             .get("capture_state") == "error")
        assert capture.closed and not window.controller.state.desired_playing
        window.open_note(window.clip_feature.snapshot["clips"][0])
        pump(qapp, window, lambda: window._note_dialog is not None)
        window._note_dialog.text.setPlainText("Иван, луп, заметка без микрофона")
        window._note_dialog.parse()
        window._note_dialog.save()
        pump(qapp, window, lambda: window._note_dialog is None)
    finally:
        finish(qapp, window)


@pytest.mark.qt
def test_close_during_capture_flushes_and_commits_partial_audio(qapp, fake_player, authored_media, tmp_path):
    from freestyle_video_player.ui.window import PlayerWindow
    from freestyle_video_player.adapters.library import Library

    path, original = microphone_fixture(tmp_path)
    window = PlayerWindow(tmp_path / "profile", show_onboarding=False, backend_factory=lambda *a, **kw: fake_player,
                          capture_factory=lambda: WorkerService(voice_main, {"input_wave": str(path), "pace": 0.2}), unified=False)
    window.show()
    window.open_media(authored_media / "vfr_lossless.mkv")
    fake_player.ready()
    pump(qapp, window, lambda: window.clip_feature.snapshot is not None)
    window.controller.state.position = 2
    window.clip_action("retro")
    pump(qapp, window, lambda: window.voice.state == "recording")
    note_id = window.voice.active["id"]
    finish(qapp, window)
    repository = Library(tmp_path / "profile/Library")
    try:
        note = repository.note(note_id)
        assert note["capture_state"] == "partial"
        with wave.open(note["audio_file"], "rb") as reader:
            saved = reader.readframes(reader.getnframes())
        assert saved and saved == original[:len(saved)]
    finally:
        repository.close()


@pytest.mark.qt
def test_audio_publish_error_interrupts_close_and_retry_succeeds(qapp, fake_player, authored_media, tmp_path):
    from freestyle_video_player.ui.window import PlayerWindow

    path, _ = microphone_fixture(tmp_path)
    window = PlayerWindow(tmp_path / "profile", show_onboarding=False, backend_factory=lambda *a, **kw: fake_player,
                          capture_factory=lambda: WorkerService(voice_main, {"input_wave": str(path), "pace": 0.2}), unified=False)
    window.show()
    window.open_media(authored_media / "vfr_lossless.mkv")
    fake_player.ready()
    pump(qapp, window, lambda: window.clip_feature.snapshot is not None)
    window.controller.state.position = 2
    window.clip_action("retro")
    pump(qapp, window, lambda: window.voice.state == "recording")
    def fail(stage):
        if stage == "audio_before_publish":
            raise OSError("simulated disk full")
    window.clip_feature.repository.library.fault = fail
    window.close()
    pump(qapp, window, lambda: not window._clip_closing and not window.voice.busy)
    assert not window.clip_feature.closed and window.voice.unsaved_audio
    assert window.centralWidget().isEnabled()
    window.clip_feature.repository.library.fault = lambda stage: None
    finish(qapp, window)
    assert window.voice.unsaved_audio is None


@pytest.mark.qt
def test_capture_process_crash_recovers_durable_pcm_without_resuming(qapp, fake_player, authored_media, tmp_path):
    from freestyle_video_player.ui.window import PlayerWindow
    from freestyle_video_player.adapters.library import Library

    path, original = microphone_fixture(tmp_path)
    window = PlayerWindow(tmp_path / "profile", show_onboarding=False, backend_factory=lambda *a, **kw: fake_player,
                          capture_factory=lambda: WorkerService(voice_main, {"input_wave": str(path), "pace": 0.2}), unified=False)
    window.show()
    try:
        window.open_media(authored_media / "vfr_lossless.mkv")
        fake_player.ready()
        pump(qapp, window, lambda: window.clip_feature.snapshot is not None)
        window.controller.play()
        window.controller.state.position = 2
        window.clip_action("retro")
        pump(qapp, window, lambda: window.voice.state == "recording")
        note_id = window.voice.active["id"]
        window.voice.capture.process.terminate()
        pump(qapp, window, lambda: not window.voice.busy and not window.voice.requests)
        assert not window.controller.state.desired_playing
    finally:
        finish(qapp, window)
    repository = Library(tmp_path / "profile/Library")
    try:
        note = repository.note(note_id)
        assert note["capture_state"] == "partial"
        with wave.open(note["audio_file"], "rb") as reader:
            saved = reader.readframes(reader.getnframes())
        assert saved and saved == original[:len(saved)]
    finally:
        repository.close()


@pytest.mark.qt
@pytest.mark.parametrize("manual_intervention", [False, True, "cancel", "eof"])
def test_capture_child_commits_original_before_resume_and_honors_manual_pause(qapp, fake_player, authored_media, tmp_path, manual_intervention):
    from freestyle_video_player.ui.window import PlayerWindow
    from freestyle_video_player.adapters.library import Library

    path, original = microphone_fixture(tmp_path)
    factory = lambda: WorkerService(voice_main, {"input_wave": str(path), "pace": True})
    window = PlayerWindow(tmp_path / "profile", show_onboarding=False, backend_factory=lambda *a, **kw: fake_player, capture_factory=factory, unified=False)
    window.show()
    try:
        window.open_media(authored_media / "vfr_lossless.mkv")
        fake_player.ready()
        pump(qapp, window, lambda: window.clip_feature.snapshot and window.clip_feature.metadata and window.clip_feature.metadata.get("sha256"))
        window.controller.play()
        window.controller.state.position = 2
        window.clip_action("retro")
        # The capture child is a spawned process; a busy Windows runner took over 15 s once.
        pump(qapp, window, lambda: window.voice.state == "recording", timeout=45)
        assert not window.controller.state.desired_playing
        if manual_intervention == "cancel":
            window.voice.config["model_path"] = "not-used-after-cancel"
            window.voice.stop("cancel")
        elif manual_intervention == "eof":
            fake_player.events.append(PlayerEvent("property", 1, ("eof-reached", True)))
            window._tick()
        elif manual_intervention:
            window.run_action("play_pause")
            window.run_action("play_pause")
        pump(qapp, window, lambda: not window.voice.busy and window.clip_feature.snapshot["clips"][0].get("note"))
        assert window.controller.state.desired_playing == (not manual_intervention)
        note_id = window.clip_feature.snapshot["clips"][0]["note"]["id"]
    finally:
        finish(qapp, window)
    repository = Library(tmp_path / "profile/Library")
    try:
        note = repository.note(note_id)
        assert note["capture_state"] == ("partial" if manual_intervention == "cancel" else "ready")
        assert note["stt_state"] == "pending"
        with wave.open(note["audio_file"], "rb") as reader:
            saved = reader.readframes(reader.getnframes())
            assert saved == (original[:len(saved)] if manual_intervention == "cancel" else original)
    finally:
        repository.close()
