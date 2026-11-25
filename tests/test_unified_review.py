"""One window: a recording opens as a one-camera session; a second camera is added in place."""

from copy import deepcopy
import shutil

import pytest

from conftest import FakePlayer
from test_clip_ui import finish, pump
from test_multicam_ui import settle


@pytest.fixture
def unified(qapp, tmp_path):
    from freestyle_video_player.ui.window import PlayerWindow
    players = []

    def factory(*args, **kwargs):
        player = FakePlayer()
        players.append(player)
        return player

    owner = PlayerWindow(tmp_path / "profile", show_onboarding=False, backend_factory=factory)
    owner.show()
    pump(qapp, owner, lambda: owner._multicam_window is not None and owner._multicam_window.controller is not None
         and not owner._multicam_window.pending)
    owner.auto_voice.setChecked(False)
    try:
        yield owner, owner._multicam_window, players
    finally:
        review = owner._multicam_window
        if review:
            review._failed_save = False
        finish(qapp, owner)


def opened(review):
    return review.project is not None and not review.pending and not review.reader.busy


@pytest.mark.qt
@pytest.mark.media
def test_recording_opens_as_one_camera_session_then_second_camera_is_added(qapp, unified, authored_media, tmp_path):
    from freestyle_video_player.domain.multicam import track_from_recordings, validate_project
    from freestyle_video_player.workers.multicam import probe_recording
    owner, review, players = unified
    assert owner.pages.currentWidget() is review
    assert owner.clip_dock.isHidden() and not owner.buttons["play_pause"].isVisible() and owner.multicam_button is None
    first = tmp_path / "training.mkv"
    shutil.copyfile(authored_media / "cfr25_lossless.mkv", first)
    owner.open_videos([first])
    pump(qapp, owner, lambda: opened(review))
    assert review.cameras == 1 and review.project["name"] == "training.mkv"
    assert review.add_camera_button.isVisible() and review.files_button.text() == "Части записи…"
    assert not review.align_button.isVisible() and not review.view_controls.isVisible() and not review.two_views.isVisible()
    settle(review.controller, review.ports)
    assert review.controller.preview_cameras == (0,)

    review.seek(.4)
    settle(review.controller, review.ports)
    review.mark_in()
    pump(qapp, owner, lambda: not review.pending)
    review.seek(1.2)
    settle(review.controller, review.ports)
    review.mark_out()
    pump(qapp, owner, lambda: review.cuts.count() == 1 and not review.pending)
    assert len(review.project["cuts"][0]["spans"]) == 1
    assert "Два ракурса" not in review.cuts.item(0).text()
    assert owner.statusBar().currentMessage() == "Фрагмент сохранён"

    primary = review.controller.controllers[0]
    review.step(1)
    assert ("command", primary.state.generation, ("frame-step",)) in review.ports[0].calls

    second = tmp_path / "camera-2.mkv"
    shutil.copyfile(authored_media / "cfr25_lossless.mkv", second)
    value = deepcopy(review.project)
    value.pop("cuts")
    value["tracks"].append(track_from_recordings([probe_recording(second)]))
    value["secondary_visible"] = True
    review.save_project(validate_project(value))
    pump(qapp, owner, lambda: review.cameras == 2 and not review.pending)
    assert review.align_button.isVisible() and review.view_controls.isVisible() and not review.add_camera_button.isVisible()
    assert review.files_button.text() == "Файлы камер…"
    assert len(review.project["cuts"]) == 1 and len(review.project["cuts"][0]["spans"]) == 1
    two_camera_id = review.project["id"]

    other = tmp_path / "other.mkv"
    shutil.copyfile(authored_media / "cfr25_lossless.mkv", other)
    owner.open_videos([other])
    pump(qapp, owner, lambda: opened(review) and review.project["name"] == "other.mkv")
    assert review.cameras == 1 and review.project["id"] != two_camera_id
    pump(qapp, owner, lambda: review.sessions.count() == 2)
    review.adjacent_session(-1)
    pump(qapp, owner, lambda: opened(review) and review.project["id"] == two_camera_id)


@pytest.mark.qt
def test_shortcuts_and_menu_actions_reach_the_review_area(qapp, unified):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    owner, review, players = unified
    assert not owner._shortcuts
    assert review.transport_buttons["step_back"].toolTip().startswith("Предыдущий кадр")
    owner.show_onboarding()
    dialog = owner._onboarding_dialog
    try:
        dialog.go(3)
        assert review.in_button.property("tourTarget") and review.retro_button.property("tourTarget")
        dialog.go(0)
        assert review.sessions.property("tourTarget") and owner.open_button.property("tourTarget")
    finally:
        dialog.reject()
    QTest.keyClick(review.sessions, Qt.Key.Key_Space)
    assert not owner.controller.state.desired_playing
