import os

import pytest

from freestyle_video_player.adapters.windows_audio import AudioApiError, OutputMuteSnapshot, WindowsOutputVolume


class OutputDevices:
    def __init__(self, defaults, unavailable=()):
        self.defaults = defaults
        self.unavailable = unavailable
        self.writes = []

    def default(self, role):
        value = self.defaults[role]
        if isinstance(value, OSError):
            raise value
        return value

    def mute(self, endpoint):
        if endpoint in self.unavailable:
            raise OSError("Disconnected profile")
        self.writes.append(endpoint)


def test_master_mute_follows_headset_profile_switch_without_changing_unmuted_outputs():
    devices = OutputDevices({0: ("headphones", True), 1: ("headphones", True),
                             2: ("speakers", False)})
    snapshot = OutputMuteSnapshot.capture(devices)
    devices.defaults = {0: ("headset-hands-free", False), 1: ("headset-hands-free", False),
                        2: ("speakers", False)}
    assert snapshot.restore(devices) == ["headphones", "headset-hands-free"]
    assert devices.writes == ["headphones", "headset-hands-free"]


def test_unmuted_output_does_not_acquire_mute_after_recording():
    devices = OutputDevices({0: ("headphones", False), 1: ("headphones", False),
                             2: OSError("No communications output")})
    snapshot = OutputMuteSnapshot.capture(devices)
    assert snapshot.restore(devices) == []
    assert devices.writes == []


def test_disconnected_old_profile_does_not_prevent_restoring_new_output():
    devices = OutputDevices({0: ("old", True), 1: OSError("No output"), 2: ("old", True)})
    snapshot = OutputMuteSnapshot.capture(devices)
    devices.defaults = {0: ("new", False), 1: OSError("No output"), 2: OSError("No output")}
    devices.unavailable = {"old"}
    assert snapshot.restore(devices) == ["new"]
    assert devices.writes == ["new"]


def test_failed_microphone_start_restores_before_error_without_retaining_old_mute(monkeypatch):
    from collections import deque
    from types import SimpleNamespace
    from PySide6 import QtCore, QtMultimedia
    from freestyle_video_player.adapters import windows_audio
    from freestyle_video_player.application import worker_service
    from freestyle_video_player.workers.voice import voice_main

    order = []
    snapshot = OutputMuteSnapshot(((0, "headphones"),))
    monkeypatch.setattr(windows_audio, "remember_output_mute", lambda: snapshot)
    monkeypatch.setattr(windows_audio, "restore_output_mute", lambda value: order.append(("restore", value)))
    monkeypatch.setattr(QtMultimedia, "QMediaDevices", SimpleNamespace(
        audioInputs=lambda: [], defaultAudioInput=lambda: SimpleNamespace(isNull=lambda: True)))
    messages = deque([{"op": "begin", "note": {"id": "note"}}, {"op": "close"}])
    connection = SimpleNamespace(poll=lambda: bool(messages))
    monkeypatch.setattr(worker_service, "receive", lambda connection: messages.popleft())
    monkeypatch.setattr(worker_service, "send", lambda connection, value: order.append(("send", value)))
    callbacks = []
    monkeypatch.setattr(QtCore, "QCoreApplication", lambda args: SimpleNamespace(
        exec=lambda: callbacks[0](), quit=lambda: None))
    monkeypatch.setattr(QtCore, "QTimer", lambda: SimpleNamespace(
        timeout=SimpleNamespace(connect=callbacks.append), start=lambda interval: None))
    voice_main(connection, SimpleNamespace(is_set=lambda: False), {})
    assert order[0] == ("restore", snapshot)
    assert order[1][0] == "send" and order[1][1]["kind"] == "capture_error"
    assert all(item == ("restore", None) for item in order[2:])


@pytest.mark.skipif(os.name != "nt", reason="Windows Core Audio COM ABI")
def test_windows_master_mute_api_can_read_native_endpoints_without_writing():
    # Hosted runners may have no output. All other COM failures are regressions.
    with WindowsOutputVolume() as devices:
        for role in (0, 1, 2):
            try:
                identity, muted = devices.default(role)
            except AudioApiError as error:
                assert error.hresult == 0x80070490  # E_NOTFOUND
            else:
                assert isinstance(identity, str) and identity
                assert isinstance(muted, bool)
