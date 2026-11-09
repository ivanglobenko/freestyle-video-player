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
