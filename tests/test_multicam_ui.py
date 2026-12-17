from copy import deepcopy
from fractions import Fraction as F

import pytest

from conftest import FakePlayer
from test_clip_ui import finish, pump
from test_multicam import project, real_project
from freestyle_video_player.application.multicam import MulticamController
from freestyle_video_player.application.player import Phase, PlayerController, PlayerEvent


def settle(controller, ports):
    for _ in range(12):
        controller.tick()
        for player, port in zip(controller.controllers, ports):
            state = player.state
            if state.phase == Phase.LOADING:
                port.ready(state.generation, duration=30)
            elif state.phase == Phase.SEEKING:
                port.events += [PlayerEvent("property", state.generation, ("time-pos", player._seek_target)),
                                PlayerEvent("restarted", state.generation, True)]
        if not controller.waiting and not any(port.events for port in ports):
            return
    raise AssertionError("Two-camera barrier did not settle")


def test_common_clock_stops_at_camera_load_and_seek_barriers_without_queued_storms():
    now = [10.]
    ports = [FakePlayer(), FakePlayer()]
    controller = MulticamController([PlayerController(port) for port in ports], clock=lambda: now[0])
    controller.set_project(project())
    settle(controller, ports)
    assert controller.present == [True, False]
    controller.play()
    controller.tick()
    now[0] += 2.5
    ports[0].events.append(PlayerEvent("property", 1, ("time-pos", 2.5)))
    controller.tick()
    assert controller.waiting and controller.position == 2.5
    calls = [len(port.calls) for port in ports]
    now[0] += 30
    for _ in range(30):
        controller.tick()
    assert controller.position == 2.5
    assert [len(port.calls) for port in ports] == calls
    settle(controller, ports)
    assert controller.playing and controller.present == [True, True]
    controller.seek(3.2)
    settle(controller, ports)
    assert [p.state.path.name for p in controller.controllers] == ["a2", "b1"]
    assert controller.controllers[0].state.position == pytest.approx(.2)
    assert controller.controllers[1].state.position == pytest.approx(2.2)
    assert [(call[2], call[3]) for call in ports[1].calls if call[0] == "property" and call[2] == "mute"] == [("mute", True)]
    controller.primary(1)
    assert ports[0].calls[-1][2:] == ("mute", True)
    assert ports[1].calls[-1][2:] == ("mute", False)


def test_manual_alignment_maps_matching_frames_and_cancel_restores_previous_mapping():
    ports = [FakePlayer(), FakePlayer()]
    controller = MulticamController([PlayerController(port) for port in ports])
    controller.set_project(project())
    settle(controller, ports)
    controller.begin_alignment()
    controller.preview(0, F(7, 2))
    controller.preview(1, F(1, 2))
    settle(controller, ports)
    value = controller.align_current()
    assert value["offset"] == [3, 1]
    assert value["position"] == [7, 2]
    settle(controller, ports)
    controller.begin_alignment()
    controller.preview(1, 2)
    settle(controller, ports)
    controller.cancel_alignment()
    settle(controller, ports)
    assert controller.project["offset"] == [3, 1]
    assert controller.position == pytest.approx(3.5)


@pytest.mark.qt
def test_side_by_side_fullscreen_pip_moves_resizes_and_keeps_native_ids(qapp):
    from PySide6.QtCore import QPoint
    from freestyle_video_player.ui.multicam_stage import MulticamStage
    stage = MulticamStage()
    stage.resize(1000, 600)
    stage.show()
    qapp.processEvents()
    try:
        ids = [int(card.surface.winId()) for card in stage.cards]
        assert stage.cards[0].geometry().right() < stage.cards[1].geometry().left()
        stage.configure(0, {"x": 1., "y": 0., "width": .28}, True)
        assert stage.cards[0].size() == stage.size()
        before = stage.cards[1].geometry()
        stage.drag(1, QPoint(-160, 100))
        assert stage.cards[1].x() < before.x() and stage.cards[1].y() > before.y()
        stage.resize_pip(1, QPoint(100, 0))
        assert stage.cards[1].width() > before.width()
        stage.resize(1200, 800)
        qapp.processEvents()
        assert stage.rect().contains(stage.cards[1].geometry())
        stage.configure(1, stage.pip)
        assert stage.cards[1].size() == stage.size()
        stage.configure(1, stage.pip, False)
        assert [int(card.surface.winId()) for card in stage.cards] == ids
    finally:
        stage.close()


@pytest.mark.qt
def test_camera_window_cuts_both_sources_saves_pip_and_restores_session(qapp, authored_media, tmp_path):
    from freestyle_video_player.ui.window import PlayerWindow
    players = []
    def factory(*args, **kwargs):
        result = FakePlayer()
        players.append(result)
        return result
    owner = PlayerWindow(tmp_path / "profile", show_onboarding=False, backend_factory=factory)
    owner.show()
    try:
        pump(qapp, owner, lambda: owner.clip_feature.ready)
        owner.auto_voice.setChecked(False)
        owner.open_multicam()
        window = owner._multicam_window
        pump(qapp, owner, lambda: window.controller is not None and not window.pending)
        window.save_project(real_project(authored_media, tmp_path))
        pump(qapp, owner, lambda: window.project is not None and not window.pending)
        settle(window.controller, players[1:])
        window.seek(.4)
        settle(window.controller, players[1:])
        window.mark_in()
        pump(qapp, owner, lambda: not window.pending)
        window.seek(1.2)
        settle(window.controller, players[1:])
        window.mark_out()
        pump(qapp, owner, lambda: window.cuts.count() == 1 and not window.pending)
        assert window.draft is None and len(window.project["cuts"][0]["spans"]) == 2
        ids = [int(card.surface.winId()) for card in window.stage.cards]
        window.toggle_fullscreen()
        qapp.processEvents()
        assert window.isFullScreen() and not window.transport.isVisible()
        window.stage.pip.update(x=.2, y=.7, width=.4)
        window.stage.layout_cards()
        window.pip_changed(window.stage.pip)
        pump(qapp, owner, lambda: not window.pending)
        window.toggle_fullscreen()
        qapp.processEvents()
        assert [int(card.surface.winId()) for card in window.stage.cards] == ids
        window.close()
        pump(qapp, owner, lambda: owner._multicam_window is None)
        assert all(player.closed for player in players[1:])
        owner.open_multicam()
        restored = owner._multicam_window
        pump(qapp, owner, lambda: restored.project is not None and not restored.pending)
        assert restored.cuts.count() == 1
        assert restored.stage.pip == {"x": .2, "y": .7, "width": .4}
        restored.close()
        pump(qapp, owner, lambda: owner._multicam_window is None)
    finally:
        if owner._multicam_window:
            owner._multicam_window._failed_save = False
            owner._multicam_window.close()
            pump(qapp, owner, lambda: owner._multicam_window is None)
        finish(qapp, owner)


@pytest.fixture
def camera_window(qapp, tmp_path):
    from freestyle_video_player.ui.window import PlayerWindow
    players = []
    def factory(*args, **kwargs):
        player = FakePlayer()
        players.append(player)
        return player
    owner = PlayerWindow(tmp_path / "profile", show_onboarding=False, backend_factory=factory)
    owner.show()
    pump(qapp, owner, lambda: owner.clip_feature.ready)
    owner.auto_voice.setChecked(False)
    owner.open_multicam()
    window = owner._multicam_window
    pump(qapp, owner, lambda: window.controller is not None and not window.pending)
    try:
        yield owner, window, players
    finally:
        owner.clip_feature.repository.library.fault = lambda stage: None
        if owner._multicam_window:
            owner._multicam_window._failed_save = False
            owner._multicam_window.close()
            pump(qapp, owner, lambda: owner._multicam_window is None)
        finish(qapp, owner)


@pytest.mark.qt
def test_paired_cut_keeps_playing_when_automatic_voice_is_disabled(qapp, camera_window, authored_media, tmp_path):
    owner, window, players = camera_window
    window.auto_voice.setChecked(False)
    window.save_project(real_project(authored_media, tmp_path))
    pump(qapp, owner, lambda: window.project is not None and not window.pending)
    settle(window.controller, players[1:])
    window.controller.play()
    window.create_cut([1, 4], [3, 4])
    pump(qapp, owner, lambda: window.cuts.count() == 1 and not window.pending)
    assert window.controller.playing
    assert len(window.project["cuts"][0]["spans"]) == 2


@pytest.mark.qt
def test_failed_new_camera_session_keeps_reviewable_values_for_retry(qapp, camera_window, authored_media, tmp_path):
    owner, window, players = camera_window
    def fail(stage):
        if stage == "multicam_project_before_commit":
            raise OSError("disk full")
    owner.clip_feature.repository.library.fault = fail
    value = real_project(authored_media, tmp_path)
    window.save_project(value)
    pump(qapp, owner, lambda: not window.pending and window._failed_save)
    assert window.project is None and window._unsaved_project["tracks"] == value["tracks"]
    assert window.retry_save.isVisible()
    owner.clip_feature.repository.library.fault = lambda stage: None
    window.retry_save.click()
    pump(qapp, owner, lambda: window.project is not None and not window.pending)
    assert not window._failed_save and not window.retry_save.isVisible()
    assert window.project["tracks"] == value["tracks"]


@pytest.mark.qt
def test_close_waits_for_older_checkpoint_then_saves_final_camera_position(qapp, camera_window, authored_media, tmp_path):
    import threading
    owner, window, players = camera_window
    window.save_project(real_project(authored_media, tmp_path))
    pump(qapp, owner, lambda: window.project is not None and not window.pending)
    settle(window.controller, players[1:])
    entered, release = threading.Event(), threading.Event()
    def hold(stage):
        if stage == "multicam_project_before_commit":
            entered.set()
            assert release.wait(5)
    owner.clip_feature.repository.library.fault = hold
    try:
        window.seek(.4)
        settle(window.controller, players[1:])
        window.save_state()
        assert entered.wait(2)
        window.seek(1.2)
        settle(window.controller, players[1:])
        project_id = window.project["id"]
        assert not window.close()
        assert owner._multicam_window is window
        release.set()
        owner.clip_feature.repository.library.fault = lambda stage: None
        pump(qapp, owner, lambda: owner._multicam_window is None)
        service = owner.clip_feature.repository
        saved = service.executor.submit(service.library.multicam_project, project_id).result(3)
        assert saved["position"] == [6, 5]
    finally:
        release.set()


@pytest.mark.qt
def test_common_note_owner_and_voice_resume_ignore_later_manual_transport(qapp, camera_window, authored_media, tmp_path, monkeypatch):
    owner, window, players = camera_window
    window.save_project(real_project(authored_media, tmp_path))
    pump(qapp, owner, lambda: window.project is not None and not window.pending)
    settle(window.controller, players[1:])
    window.create_cut([1, 4], [3, 4])
    pump(qapp, owner, lambda: window.cuts.count() == 1 and not window.pending)
    window.open_note()
    pump(qapp, owner, lambda: window.note_panel.note is not None)
    assert window.note_panel.isVisible() and owner._note_dialog is None
    window.note_panel.close_panel()
    assert not window.note_panel.isVisible()
    recorded = []
    monkeypatch.setattr(owner, "begin_voice", lambda clip, lease: recorded.append((clip, lease)))
    cut = window.project["cuts"][0]
    window.record_note(cut, True)
    lease = recorded[-1][1]
    window.voice_resume(lease)
    assert window.controller.playing
    window.pause()
    window.voice_resume(lease)
    assert not window.controller.playing
    assert recorded[-1][0] == cut["clip"]["id"]
