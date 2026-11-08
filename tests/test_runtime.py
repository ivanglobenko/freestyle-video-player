import json
import os
from pathlib import Path
import subprocess
import sys

from freestyle_video_player.application.settings import DEFAULT_SHORTCUTS, SettingsStore


def test_spawn_roundtrip_has_a_distinct_process_and_no_gui_import():
    result = subprocess.run([sys.executable, "-m", "freestyle_video_player", "--worker-smoke"],
                            capture_output=True, text=True, encoding="utf-8", timeout=20)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["passed"] and report["protocol_version"] == 1
    assert report["pid"] != os.getpid()


def test_package_and_help_do_not_load_gui_or_dlls():
    code = "import freestyle_video_player,sys; assert 'PySide6' not in sys.modules; assert 'av' not in sys.modules"
    subprocess.run([sys.executable, "-c", code], check=True, timeout=5)
    result = subprocess.run([sys.executable, "-m", "freestyle_video_player", "--help"],
                            env={**os.environ, "PYTHONIOENCODING": "cp1252"},
                            capture_output=True, text=True, encoding="utf-8", timeout=5)
    assert result.returncode == 0 and "--worker-smoke" in result.stdout
    assert "Локальные видеофайлы" in result.stdout


def test_settings_roundtrip_and_failed_replace_keeps_original(tmp_path, monkeypatch):
    store = SettingsStore(tmp_path)
    values = dict(DEFAULT_SHORTCUTS, back="A", forward="D")
    store.save(values)
    assert SettingsStore(tmp_path).load() == values
    original = store.path.read_bytes()

    def fail(*args):
        raise OSError("disk failure")

    monkeypatch.setattr("freestyle_video_player.application.settings.os.replace", fail)
    import pytest
    with pytest.raises(OSError):
        store.save(dict(values, back="B"))
    assert store.path.read_bytes() == original
    assert not list(tmp_path.glob(".settings-*.tmp"))


def test_probe_without_native_runtime_exits_with_failure_report(tmp_path):
    report = tmp_path / "probe.json"
    result = subprocess.run([
        sys.executable, "-m", "freestyle_video_player", "--probe", "one.mp4",
        "--mpv-library", str(tmp_path / "missing.dll"), "--diagnostics", str(report),
        "--data-dir", str(tmp_path / "data"),
    ], env={**os.environ, "QT_QPA_PLATFORM": "offscreen"}, capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert result.returncode == 2, result.stderr
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["probe"]["passed"] is False
    assert "4k60" in data["not_verified"]


def test_valid_json_with_wrong_settings_shape_does_not_crash_as_attribute_error(tmp_path):
    import pytest
    store = SettingsStore(tmp_path)
    store.path.write_text("[]")
    with pytest.raises(ValueError, match="формат"):
        store.load()
