import os

import pytest

from freestyle_video_player.application.player import PlayerEvent


class FakePlayer:
    """Explicit transport double; never used as a playback acceptance backend."""

    api_version = "test-double"

    def __init__(self, *args, **kwargs):
        self.events = []
        self.calls = []
        self.closed = False

    def load(self, path, generation):
        self.calls.append(("load", generation, path))

    def command(self, args, generation):
        self.calls.append(("command", generation, args))

    def set_property(self, name, value, generation):
        self.calls.append(("property", generation, name, value))

    def poll(self):
        events, self.events = self.events, []
        return events

    def close(self):
        self.closed = True

    def ready(self, generation=1, duration=30):
        self.events += [PlayerEvent("loaded", generation),
                        PlayerEvent("property", generation, ("duration", duration)),
                        PlayerEvent("restarted", generation)]


@pytest.fixture
def fake_player():
    return FakePlayer()


@pytest.fixture(scope="session")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app
