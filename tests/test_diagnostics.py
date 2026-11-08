import json

import pytest

from freestyle_video_player.application.diagnostics import write_report


def test_report_cannot_replace_input_or_a_hardlink_to_it(tmp_path):
    source = tmp_path / "training.mp4"
    original = b"user video bytes"
    source.write_bytes(original)
    alias = tmp_path / "report.json"
    alias.hardlink_to(source)
    for target in (source, alias):
        with pytest.raises(ValueError, match="исходным видео"):
            write_report(target, {"passed": True}, [source])
    assert source.read_bytes() == alias.read_bytes() == original


def test_report_failure_leaves_previous_result_and_no_staging_files(tmp_path, monkeypatch):
    report = tmp_path / "report.json"
    write_report(report, {"passed": False})

    def fail(*args):
        raise OSError("disk unavailable")

    monkeypatch.setattr("freestyle_video_player.application.diagnostics.os.replace", fail)
    with pytest.raises(OSError):
        write_report(report, {"passed": True})
    assert json.loads(report.read_text(encoding="utf-8")) == {"passed": False}
    assert not list(tmp_path.glob(".diagnostics-*.tmp"))
