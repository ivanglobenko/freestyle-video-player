"""Camera alignment: nearest frame outside a recording, moving together, record edge, primary only."""

from fractions import Fraction as F

import pytest

from conftest import FakePlayer
from test_multicam import recording
from test_multicam_ui import camera_window  # noqa: F401  (fixture)
from freestyle_video_player.application.multicam import MulticamController
from freestyle_video_player.application.player import Phase, PlayerController, PlayerEvent
from freestyle_video_player.domain.multicam import (nearest_camera_time, parse_clock, seconds, track_from_recordings,
                                                    validate_project)


def owner_case():
    """The owner's session: camera 2 ended before the current moment."""
    tracks = [track_from_recordings([recording("cam1", duration=parse_clock("01:26:30"))]),
              track_from_recordings([recording("cam2", duration=parse_clock("01:09:07"))])]
    return validate_project({"tracks": tracks, "offset": parse_clock("00:06:38.464"), "name": "Training"})


def engine(lengths):
    ports = [FakePlayer(), FakePlayer()]
    controller = MulticamController([PlayerController(port) for port in ports], clock=lambda: 10.)

    def settle():
        for _ in range(20):
            controller.tick()
            for player, port, length in zip(controller.controllers, ports, lengths):
                state = player.state
                if state.phase == Phase.LOADING:
                    port.ready(state.generation, duration=length)
                elif state.phase == Phase.SEEKING:
                    port.events += [PlayerEvent("property", state.generation, ("time-pos", player._seek_target)),
                                    PlayerEvent("restarted", state.generation, True)]
            shown = [c for c in range(2) if (controller._preview[c] if controller.aligning else controller.present[c])]
            if not any(port.events for port in ports) and not any(controller._needs_seek[c] for c in shown):
                if all(p.state.phase != Phase.SEEKING for p in controller.controllers):
                    return
        raise AssertionError("alignment did not settle")
    return controller, ports, settle


def test_nearest_frame_of_a_camera_that_already_ended_does_not_change_the_offset():
    value = owner_case()
    controller, ports, settle = engine([5190, 4147])
    position = parse_clock("01:16:54.072")
    controller.set_project(value, at=position)
    settle()
    assert controller.present == [True, False]
    controller.begin_alignment()
    settle()
    last_frame = parse_clock("01:09:07") - F(1, 25)
    assert controller.present == [True, True]
    assert controller.align_elapsed(0) == pytest.approx(float(position))
    assert controller.align_elapsed(1) == pytest.approx(float(last_frame))
    assert controller.alignment_ready() and not controller.moved
    assert controller.shift_value() == parse_clock("00:06:38.464")
    saved = controller.align_current(primary=1)
    assert saved["offset"] == value["offset"] and saved["primary"] == 1
    assert seconds(saved["position"]) == pytest.approx(float(position), abs=1e-6)
    assert nearest_camera_time(value, 1, F(-5)) == 0


def test_moving_together_keeps_the_offset_and_stops_both_at_the_record_edge():
    value = owner_case()
    controller, ports, settle = engine([5190, 4147])
    controller.set_project(value, at=parse_clock("00:30:00"))
    settle()
    controller.begin_alignment()
    controller.together = True
    settle()
    first, second = controller.align_elapsed(0), controller.align_elapsed(1)
    controller.jump(0, -10)
    settle()
    assert controller.align_elapsed(0) == pytest.approx(first - 10)
    assert controller.align_elapsed(1) == pytest.approx(second - 10)
    # Camera 2 is shorter: a jump past its end stops both at its last frame.
    controller.jump(1, 3 * 3600)
    settle()
    limit = float(parse_clock("01:09:07") - F(1, 25))
    assert controller.align_elapsed(1) == pytest.approx(limit)
    assert controller.align_elapsed(0) - controller.align_elapsed(1) == pytest.approx(first - second)
    assert controller.moved and not controller.relative_moved
    assert controller.shift_value() == parse_clock("00:06:38.464")
    # Playing together at the last frame does not start either camera.
    controller.play_preview(0)
    assert not controller.preview_playing(0) and not controller.preview_playing(1)
    saved = controller.align_current()
    assert saved["offset"] == value["offset"]


def test_playing_together_stops_both_when_one_reaches_its_end():
    value = owner_case()
    controller, ports, settle = engine([5190, 4147])
    controller.set_project(value, at=parse_clock("01:15:00"))
    settle()
    controller.begin_alignment()
    controller.together = True
    settle()
    controller.jump(0, -2)
    settle()
    controller.play_preview(0)
    controller.tick()
    assert controller.controllers[0].state.desired_playing and controller.controllers[1].state.desired_playing
    generation = controller.controllers[1].state.generation
    ports[1].events.append(PlayerEvent("property", generation, ("eof-reached", True)))
    controller.tick()
    assert not controller.preview_playing(0) and not controller.preview_playing(1)
    assert not any(player.state.desired_playing for player in controller.controllers)


def test_moving_one_camera_changes_the_offset_and_cancel_restores_everything():
    value = owner_case()
    controller, ports, settle = engine([5190, 4147])
    controller.set_project(value, at=parse_clock("00:30:00"))
    settle()
    controller.begin_alignment()
    settle()
    controller.jump(1, 5)
    settle()
    assert controller.relative_moved
    assert controller.shift_value() == parse_clock("00:06:38.464") - 5
    controller.primary(1)
    controller.cancel_alignment()
    settle()
    assert not controller.aligning
    assert controller.project["offset"] == value["offset"] and controller.project["primary"] == 0
    assert controller.position == pytest.approx(float(parse_clock("00:30:00")))
    controller.begin_alignment()
    settle()
    controller.jump(1, 5)
    settle()
    saved = controller.align_current()
    assert seconds(saved["offset"]) == parse_clock("00:06:38.464") - 5


@pytest.mark.qt
def test_alignment_view_cancels_with_esc_and_cross_and_saves_only_the_primary_camera(qapp, camera_window, authored_media, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from test_clip_ui import pump
    from test_multicam import real_project
    from test_multicam_ui import settle as settle_window
    owner, window, players = camera_window
    window.save_project(real_project(authored_media, tmp_path))
    pump(qapp, owner, lambda: window.project is not None and not window.pending and not window.analysis.busy)
    settle_window(window.controller, players[1:])
    window.timer.stop()
    window.seek(.5)
    settle_window(window.controller, players[1:])
    offset = window.project["offset"]
    view = window.alignment_view
    # Esc inside the time field closes the view and restores ordinary review.
    window.alignment()
    assert view.active and view.top.isVisible() and view.bottom.isVisible()
    assert not window.transport.isVisible() and not window.header.isVisible()
    assert all(card.isVisible() for card in window.stage.cards)
    view.fields[1].setFocus()
    view.press(1, 10)
    QTest.keyClick(view.fields[1], Qt.Key.Key_Escape)
    assert not view.active and window.transport.isVisible()
    assert window.controller.project["offset"] == offset and window.controller.position == pytest.approx(.5)
    # The cross does the same.
    window.alignment()
    view.radios[1].click()
    assert window.controller.project["primary"] == 1
    view.close_button.click()
    assert not view.active and window.controller.project["primary"] == 0 and window.stage.primary == 0
    # Applying without moving the cameras apart saves only the primary camera.
    window.alignment()
    view.radios[1].click()
    view.together.setChecked(True)
    view.press(0, -1 / 4)
    settle_window(window.controller, players[1:])
    view.refresh()
    assert view.apply.isEnabled() and not window.controller.relative_moved
    view.apply.click()
    assert not view.active
    pump(qapp, owner, lambda: not window.pending)
    assert window.project["offset"] == offset and window.project["primary"] == 1 and window.stage.primary == 1
