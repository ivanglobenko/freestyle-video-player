from pathlib import Path

import pytest

from freestyle_video_player.application.voice import VoiceCoordinator


class Clips:
    closed = False
    media = None

    def __init__(self, path):
        self.root = path / "Library"
        self.calls = []

    def external(self, operation, *args):
        self.calls.append((operation, args))
        return str(len(self.calls))


def config(path=""):
    return {"automatic": True, "device_id": "", "model_path": path}


def model_marker(folder):
    # Discovery only checks the marker; full weight/hash validation remains in STT.
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text("{}", encoding="utf-8")


@pytest.mark.parametrize("location", ["user", "bundle", "external"])
def test_frozen_model_discovery_includes_user_data_and_exe_folder(tmp_path, monkeypatch, location):
    from freestyle_video_player.application import models as voice  # discovery lives there

    data, bundle, executable = tmp_path / "profile", tmp_path / "internal", tmp_path / "portable/app.exe"
    monkeypatch.setattr(voice.sys, "_MEIPASS", str(bundle), raising=False)
    monkeypatch.setattr(voice.sys, "frozen", True, raising=False)
    monkeypatch.setattr(voice.sys, "executable", str(executable))
    folders = {"user": data / "models/whisper-small", "bundle": bundle / "models/whisper-small",
               "external": executable.parent / "models/whisper-small"}
    model_marker(folders[location])
    if location == "user":
        model_marker(folders["bundle"])
    coordinator = VoiceCoordinator(Clips(data))
    coordinator.configure(config())
    assert coordinator.config["model_path"] == str(folders[location])


def test_explicit_model_choice_is_preserved(tmp_path):
    model_marker(tmp_path / "models/whisper-small")
    model_marker(tmp_path / "my-model")
    coordinator = VoiceCoordinator(Clips(tmp_path))
    chosen = str(tmp_path / "my-model")
    coordinator.configure(config(chosen))
    assert coordinator.config["model_path"] == chosen


def test_saved_path_into_an_old_installation_falls_back_to_the_bundled_model(tmp_path, monkeypatch):
    """The resolved bundle path was saved with other settings; a new install lives elsewhere."""
    from freestyle_video_player.application import models
    from freestyle_video_player.application.processing import ProcessingCoordinator
    bundle = tmp_path / "new-install/_internal"
    monkeypatch.setattr(models.sys, "_MEIPASS", str(bundle), raising=False)
    model_marker(bundle / "models/whisper-small")
    model_marker(bundle / "models/yolo11s-seg")
    stale = str(tmp_path / "old-install/_internal/models/whisper-small")
    coordinator = VoiceCoordinator(Clips(tmp_path / "profile"))
    coordinator.configure(config(stale))
    assert coordinator.config["model_path"] == str(bundle / "models/whisper-small")
    processing = ProcessingCoordinator.__new__(ProcessingCoordinator)
    processing.clips = Clips(tmp_path / "profile")
    processing.configure({"export_root": "", "model_path": stale.replace("whisper-small", "yolo11s-seg")})
    assert processing.settings["model_path"] == str(bundle / "models/yolo11s-seg")
    monkeypatch.setattr(models.sys, "_MEIPASS", str(tmp_path / "none"), raising=False)
    coordinator.configure(config(stale))
    assert coordinator.config["model_path"] == stale


def test_model_prepared_after_startup_is_found_on_retry(tmp_path):
    clips = Clips(tmp_path)
    coordinator = VoiceCoordinator(clips)
    coordinator.configure(config())
    coordinator.retry("existing-note")
    events = coordinator.poll()
    assert not clips.calls and any("Заметки" in event.get("message", "") for event in events)
    folder = tmp_path / "models/whisper-small"
    model_marker(folder)
    coordinator.retry("existing-note")
    coordinator.poll()
    assert clips.calls == [("queue_stt", ("existing-note", str(folder)))]
