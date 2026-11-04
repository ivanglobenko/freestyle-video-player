from pathlib import Path

from freestyle_video_player.application.player import Phase, PlayerController, PlayerEvent


def ready_controller(fake_player):
    controller = PlayerController(fake_player)
    controller.open("one.mp4")
    fake_player.ready()
    controller.poll()
    return controller


def test_load_ack_does_not_mean_a_frame_is_ready(fake_player):
    controller = PlayerController(fake_player)
    controller.open("one.mp4")
    controller.handle(PlayerEvent("command_ack", 1, "load"))
    controller.handle(PlayerEvent("loaded", 1))
    assert controller.state.phase == Phase.LOADING
    assert not controller.can_control
    controller.handle(PlayerEvent("restarted", 1))
    assert controller.can_control and controller.state.phase == Phase.PAUSED


def test_repeated_three_second_requests_accumulate_and_coalesce(fake_player):
    controller = ready_controller(fake_player)
    controller.state.position = 5
    controller.seek_relative(3)
    controller.seek_relative(3)
    controller.seek_relative(3)
    commands = [call for call in fake_player.calls if call[0] == "command"]
    assert len(commands) == 1 and commands[0][2][1] == "8.000000000"
    controller.handle(PlayerEvent("command_ack", 1, "command"))
    assert controller.state.phase == Phase.SEEKING
    controller.handle(PlayerEvent("restarted", 1))
    assert fake_player.calls[-1][2][1] == "14.000000000"
    controller.handle(PlayerEvent("restarted", 1))
    assert controller.state.phase == Phase.PAUSED


def test_latest_open_wins_without_overlapping_native_loads(fake_player):
    controller = PlayerController(fake_player)
    for name in ("one.mp4", "two.mp4", "three.ts"):
        controller.open(name)
    assert len(fake_player.calls) == 1
    fake_player.ready(1, duration=9)
    controller.poll()
    assert fake_player.calls[-1] == ("load", 3, Path("three.ts").absolute())
    assert controller.state.duration is None
    assert controller.state.phase == Phase.LOADING
    fake_player.ready(3, duration=13.32)
    controller.poll()
    controller.handle(PlayerEvent("error", 1, "old load failed"))
    controller.handle(PlayerEvent("property", 1, ("time-pos", 8)))
    assert controller.state.phase == Phase.PAUSED
    assert controller.state.duration == 13.32 and controller.state.position == 0


def test_pause_intent_survives_seek_completion(fake_player):
    controller = ready_controller(fake_player)
    controller.toggle_pause()
    controller.seek_relative(3)
    controller.toggle_pause()
    controller.handle(PlayerEvent("restarted", 1))
    assert controller.state.phase == Phase.PAUSED
    assert not controller.state.desired_playing


def test_failed_open_can_be_replaced_by_a_new_file(fake_player):
    controller = PlayerController(fake_player)
    controller.open("missing.mp4")
    controller.handle(PlayerEvent("error", 1, "File not found"))
    assert controller.state.phase == Phase.ERROR
    controller.open("working.ts")
    fake_player.ready(2)
    controller.poll()
    assert controller.state.phase == Phase.PAUSED
    assert not controller.state.error


def test_step_queue_is_bounded_and_ack_does_not_claim_identity(fake_player):
    controller = ready_controller(fake_player)
    for _ in range(200):
        controller.step(1)
    commands = [call for call in fake_player.calls if call[0] == "command"]
    assert len(commands) == 32
    controller.handle(PlayerEvent("step_ack", 1))
    assert controller.state.position == 0
    controller.step(-1)
    assert fake_player.calls[-1][2] == ("frame-back-step",)


def test_rejected_seek_releases_queue_for_retry(fake_player):
    controller = ready_controller(fake_player)
    controller.seek(8)
    controller.handle(PlayerEvent("command_error", 1, {"kind": "command", "message": "seek rejected"}))
    assert controller.can_control and controller.state.phase == Phase.PAUSED
    controller.seek(12)
    assert fake_player.calls[-1][2][1] == "12.000000000"
    assert not controller.state.error


def test_late_restart_cannot_resurrect_a_failed_load(fake_player):
    controller = PlayerController(fake_player)
    controller.open("bad.ts")
    controller.handle(PlayerEvent("error", 1, "decode failed"))
    controller.handle(PlayerEvent("restarted", 1))
    assert controller.state.phase == Phase.ERROR and not controller.can_control


def test_immediate_command_rejection_does_not_leave_a_phantom_seek(fake_player, monkeypatch):
    import pytest
    controller = ready_controller(fake_player)
    original = fake_player.command

    def fail(*args):
        raise RuntimeError("command queue full")

    monkeypatch.setattr(fake_player, "command", fail)
    with pytest.raises(RuntimeError):
        controller.seek(10)
    assert controller.state.phase == Phase.PAUSED
    monkeypatch.setattr(fake_player, "command", original)
    controller.seek_relative(3)
    assert fake_player.calls[-1][2][1] == "3.000000000"
