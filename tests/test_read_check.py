import io
import json


def test_read_check_reports_every_step_and_errors(authored_media, tmp_path):
    from freestyle_video_player.workers.read_check import run_read_check

    out = io.StringIO()
    code = run_read_check([authored_media / "cfr25_lossless.mkv", tmp_path / "missing.mp4"], out)
    events = [json.loads(line) for line in out.getvalue().splitlines()]
    steps = [event["step"] for event in events]
    assert code == 1 and steps[0] == "worker_started" and steps[-1] == "finished"
    assert "done" in steps and steps.count("error") == 1


def test_uncaught_errors_are_logged_in_the_data_folder(tmp_path, monkeypatch):
    import sys
    from freestyle_video_player.__main__ import log_uncaught_errors

    monkeypatch.setattr(sys, "excepthook", lambda *args: None)
    log_uncaught_errors(tmp_path)
    try:
        raise ValueError("boom in a slot")
    except ValueError:
        sys.excepthook(*sys.exc_info())
    assert "ValueError: boom in a slot" in (tmp_path / "logs/errors.log").read_text(encoding="utf-8")


def test_files_dialog_shows_an_error_instead_of_reading_forever(qapp, monkeypatch):
    import freestyle_video_player.ui.multicam_dialogs as dialogs

    class Worker:
        reported_dead = False

        def __init__(self, events):
            self.events = events

        def poll(self):
            events, self.events = self.events, []
            return events

        def close(self):
            pass

    dialog = dialogs.CameraFilesDialog(None)
    try:
        dialog.apply_items(0, [{"path": "/v/a.mts", "_pending": True}])
        dialog.pending["t"] = (0, ["/v/a.mts"])
        item = {"path": "/v/a.mts", "duration": [4, 1], "recorded_at": None}
        dialog.worker = Worker([{"kind": "camera_files", "token": "t", "items": [item], "errors": []}])
        monkeypatch.setattr(dialogs, "natural_name", lambda name: 1 / 0)
        dialog.poll()
        value, = dialog.items(0)
        assert not dialog.pending and "ZeroDivisionError" in value["_error"] and not value["_pending"]
        assert "ZeroDivisionError" in dialog.status.text()
    finally:
        dialog.timer.stop()
        dialog.close()


def test_camera_files_keep_ints_qt_cannot_hold(qapp):
    """Windows file ids exceed Qt's integers; the dialog must still list the file."""
    from freestyle_video_player.ui import multicam_dialogs as dialogs

    class Worker:
        def __init__(self, events):
            self.events = events

        def poll(self):
            events, self.events = self.events, []
            return events

        def close(self):
            pass

    identity = {"path": "/v/a.mts", "size_bytes": 34 * 2**30, "mtime_ns": 1795102539000000000,
                "device": 2**40, "file_id": 2**64 - 5, "quick_sha256": "0" * 64}
    dialog = dialogs.CameraFilesDialog(None)
    try:
        dialog.apply_items(0, [{"path": "/v/a.mts", "_pending": True}])
        dialog.pending["t"] = (0, ["/v/a.mts"])
        item = {"path": "/v/a.mts", "identity": identity, "duration": [4, 1], "recorded_at": None}
        dialog.worker = Worker([{"kind": "camera_files", "token": "t", "items": [item], "errors": []}])
        dialog.poll()
        value, = dialog.items(0)
        assert not dialog.pending and not value.get("_error") and value["identity"]["file_id"] == 2**64 - 5
        assert "Чтение" not in dialog.lists[0].item(0).text()
        dialog.apply_items(0, dialog.items(0))
        assert len(dialog.values) == 1
    finally:
        dialog.timer.stop()
        dialog.close()
