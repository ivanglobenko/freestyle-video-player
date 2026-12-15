"""Playback synchronization must not turn ordinary decoder latency into seeks."""

import pytest

from conftest import FakePlayer
from test_multicam import project
from test_multicam_ui import settle
from freestyle_video_player.application.multicam import MulticamController
from freestyle_video_player.application.player import Phase, PlayerController, PlayerEvent


def seek_count(port):
    return sum(call[0] == "command" and call[2][0] == "seek" for call in port.calls)


def report_positions(controller, ports, at):
    for camera, (port, player) in enumerate(zip(ports, controller.controllers)):
        value = at[camera]
        port.events.append(PlayerEvent("property", player.state.generation, ("time-pos", value)))


def running_pair():
    now = [10.]
    ports = [FakePlayer(), FakePlayer()]
    controller = MulticamController([PlayerController(port) for port in ports], clock=lambda: now[0])
    controller.set_project(project(), at=1.2)
    settle(controller, ports)
    controller.play()
    controller.tick()
    return controller, ports, now


def test_equal_decoder_latency_does_not_pause_and_seek_synchronized_cameras():
    controller, ports, now = running_pair()
    before = [seek_count(port) for port in ports]
    for frame in range(1, 17):
        elapsed = frame * .05
        now[0] = 10. + elapsed
        actual = 1.2 + max(0, elapsed - .2)
        report_positions(controller, ports, [actual, actual - 1.])
        controller.tick()
        if controller.waiting:
            settle(controller, ports)
    assert [seek_count(port) for port in ports] == before
    assert controller.playing and not controller.waiting
    assert controller.position == pytest.approx(1.8, abs=.06)


def test_correcting_a_lagging_follower_keeps_the_reference_camera_running():
    controller, ports, now = running_pair()
    before = [seek_count(port) for port in ports]
    for frame in range(1, 5):
        now[0] += .5
        report_positions(controller, ports, [1.5 + frame * .1, .05 + frame * .1])
        controller.tick()
    assert seek_count(ports[0]) == before[0]
    assert controller.controllers[0].state.desired_playing
    assert controller.playing and not controller.waiting
    assert 1 <= seek_count(ports[1]) - before[1] <= 1


def test_moderate_drift_changes_only_follower_speed_and_restores_it_on_camera_switch():
    controller, ports, now = running_pair()
    before = [seek_count(port) for port in ports]
    now[0] += .5
    report_positions(controller, ports, [1.7, .58])
    controller.tick()
    assert [seek_count(port) for port in ports] == before
    assert [c.state.speed for c in controller.controllers] == [1., 1.05]
    now[0] += .5
    report_positions(controller, ports, [2.2, 1.2])
    controller.tick()
    assert [c.state.speed for c in controller.controllers] == [1., 1.]
    now[0] += .5
    report_positions(controller, ports, [2.6, 1.48])
    controller.tick()
    assert controller.controllers[1].state.speed == 1.05
    controller.primary(1)
    assert [c.state.speed for c in controller.controllers] == [1., 1.]
    assert controller.controllers[0].state.desired_playing


def test_follower_recovery_keeps_seek_phase_and_manual_seek_still_waits_for_both():
    controller, ports, now = running_pair()
    for _ in range(2):
        now[0] += .5
        report_positions(controller, ports, [1.8, .1])
        controller.tick()
    assert controller._recovering == {1}
    assert controller.controllers[1].state.phase == Phase.SEEKING
    controller.seek(4.2)
    controller.tick()
    assert controller.waiting
    assert not any(c.state.desired_playing for c in controller.controllers)
    settle(controller, ports)
    assert controller.position == pytest.approx(4.2)
    assert controller.indices == [1, 1]
    assert not controller._recovering


def test_cached_lookup_keeps_part_boundaries_and_recording_gaps():
    from freestyle_video_player.domain.multicam import locate
    value = project()
    value['tracks'][0]['parts'][1]['start'] = [4, 1]
    value['offset'] = [-1, 2]
    controller = MulticamController([PlayerController(FakePlayer()) for _ in range(2)])
    controller.set_project(value)
    for at in (-1, -.5, 0, .25, 2.5, 2.99999, 3, 3.5, 4, 5.5, 6, 7):
        for camera in range(2):
            exact = locate(value, camera, at)
            cached = controller.location(camera, at)
            if exact is None:
                assert cached is None
            else:
                assert cached == pytest.approx((exact[0], float(exact[1])))


def test_position_uses_fresh_generation_and_caps_extrapolation_if_decoder_stalls():
    controller, ports, now = running_pair()
    now[0] += .5
    for port, player in zip(ports, controller.controllers):
        port.events.append(PlayerEvent('property', player.state.generation - 1, ('time-pos', 20)))
    report_positions(controller, ports, [1.7, .7])
    controller.tick()
    assert controller.position == pytest.approx(1.7)
    now[0] += 5
    controller.tick()
    assert controller.position == pytest.approx(1.9)
    assert controller.indices == [0, 0]


def test_decimal_boundaries_are_converted_after_exact_offset_arithmetic():
    value = project()
    value['offset'] = [1, 10]
    value['tracks'][1]['parts'][0]['duration'] = [1, 10]
    value['tracks'][1]['parts'][1]['start'] = [1, 10]
    value['tracks'][1]['parts'][1]['duration'] = [2, 10]
    controller = MulticamController([PlayerController(FakePlayer()) for _ in range(2)])
    controller.set_project(value)
    assert controller.location(1, .2) == (1, 0.)
    assert controller.location(1, .4) is None
