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

    def set_recording_status(self, text, generation):
        self.calls.append(("recording_status", generation, text))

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


@pytest.fixture(scope="session")
def authored_media(tmp_path_factory):
    from frame_oracle import generate
    path = generate(tmp_path_factory.mktemp("m2-authored") / "media")
    return path.parent


@pytest.fixture
def library(tmp_path, authored_media):
    from freestyle_video_player.adapters.files import identify
    from freestyle_video_player.adapters.library import Library
    from freestyle_video_player.adapters.media import index_source

    root = tmp_path / "Library"
    repository = Library(root)
    path = authored_media / "vfr_lossless.mkv"
    snapshot = repository.bind_source(path, "open-1")
    metadata = list(index_source(path, identify(path), root / "cache/frame-index"))[-1]["metadata"]
    repository.accept_index("open-1", metadata)
    yield repository, snapshot, metadata
    repository.close()
