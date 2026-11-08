import threading
from pathlib import Path

import pytest

from freestyle_video_player.application.processing import ProcessingCoordinator


class Clips:
    token = "source"

    def __init__(self, root):
        self.root = root
        self.calls = []

    def external(self, op, *args):
        self.calls.append((op, args))
        return str(len(self.calls))


class Worker:
    reported_dead = False

    def __init__(self):
        self.cancel = threading.Event()
        self.events = []
        self.tasks = []

    def poll(self):
        events, self.events = self.events, []
        return events

    def request(self, task):
        self.tasks.append(task)


def reply(coordinator, request, result=None, error=None):
    event = {"kind": "repository", "id": request, "context": "source"}
    event.update(error=error) if error else event.update(result=result)
    assert coordinator.consume(event)


def state_reply(coordinator, job, state, result=None, error=None):
    request = next(key for key, value in coordinator._export_updates.items() if value == (job, state))
    reply(coordinator, request, {"id": job, "state": state, "result": result, "error": error})


@pytest.mark.qt
def test_export_feedback_tracks_pause_phases_and_only_reports_success_after_sql_receipt(qapp, tmp_path):
    from freestyle_video_player.ui.export_status import ExportStatusPanel
    coordinator = ProcessingCoordinator(Clips(tmp_path))
    coordinator.worker = Worker()
    panel = ExportStatusPanel()
    request = coordinator.export(["clip-a", "clip-b"], tmp_path)
    panel.apply(coordinator.export_progress.snapshot())
    assert "Подготовка" in panel.title.text() and not panel.isHidden()
    assert panel.progress.maximum() == 0 and not panel.open_folder.isEnabled()
    with pytest.raises(ValueError, match="уже идёт"):
        coordinator.export(["clip-c"], tmp_path)
    reply(coordinator, request, [{"id": "job-a"}, {"id": "job-b"}])
    coordinator.poll(suspended=True)
    panel.apply(coordinator.export_progress.snapshot())
    assert "на паузе" in panel.title.text() and "Распознаётся" in panel.status.text()
    assert panel.property("state") == "paused" and panel.progress.maximum() == 100
    assert coordinator.pause.is_set()
    for phase, fraction in (("encoding", .5), ("verifying", 1)):
        coordinator.worker.events = [{"kind": "processing_progress", "id": "job-a", "phase": phase, "value": fraction}]
        coordinator.poll()
        panel.apply(coordinator.export_progress.snapshot())
        assert "1 из 2" in panel.title.text()
        assert panel.progress.value() == round(fraction * 100)
        assert "завершён" not in panel.title.text() and not panel.open_folder.isEnabled()
    result_a = {"video_path": str(tmp_path / "a.mp4")}
    coordinator.worker.events = [{"kind": "processing_done", "id": "job-a", "result": result_a}]
    coordinator.poll()
    assert coordinator.export_progress.snapshot()["verified"] == 0
    state_reply(coordinator, "job-a", "verified", result_a)
    panel.apply(coordinator.export_progress.snapshot())
    assert "2 из 2" in panel.title.text() and "Готово: 1 из 2" in panel.summary.text()
    result_b = {"video_path": str(tmp_path / "b.mp4")}
    coordinator.worker.events = [{"kind": "processing_done", "id": "job-b", "result": result_b}]
    coordinator.poll()
    assert coordinator.export_busy
    state_reply(coordinator, "job-b", "verified", result_b)
    panel.apply(coordinator.export_progress.snapshot())
    assert not coordinator.export_busy and "Экспорт завершён" in panel.title.text()
    assert panel.progress.value() == 100 and panel.open_folder.isEnabled()
    assert not panel.cancel.isVisible()
    panel.hide_result()
    panel.apply(coordinator.export_progress.snapshot())
    assert panel.isHidden()
    coordinator.export(["clip-c"], tmp_path)
    panel.apply(coordinator.export_progress.snapshot())
    assert not panel.isHidden() and "Подготовка" in panel.title.text()
    panel.close()


def test_cancel_before_preparation_receipt_never_enqueues_exports_or_cancels_analysis(tmp_path):
    coordinator = ProcessingCoordinator(Clips(tmp_path))
    coordinator.analysis = {"id": "retained"}
    request = coordinator.export(["a", "b"], tmp_path)
    coordinator.cancel_exports()
    reply(coordinator, request, [{"id": "job-a"}, {"id": "job-b"}])
    assert not coordinator.queue and coordinator.export_progress.state == "cancelling"
    state_reply(coordinator, "job-a", "cancelled")
    state_reply(coordinator, "job-b", "cancelled")
    assert coordinator.export_progress.state == "cancelled" and not coordinator.export_busy
    assert coordinator.analysis == {"id": "retained"}


@pytest.mark.qt
def test_export_cancellation_and_errors_report_partial_batch_without_losing_verified_files(qapp, tmp_path):
    from freestyle_video_player.ui.export_status import ExportStatusPanel
    coordinator = ProcessingCoordinator(Clips(tmp_path))
    coordinator.worker = Worker()
    request = coordinator.export(["a", "b", "c"], tmp_path)
    reply(coordinator, request, [{"id": name} for name in ("a", "b", "c")])
    coordinator.poll()
    result = {"video_path": str(tmp_path / "a.mp4")}
    coordinator.worker.events = [{"kind": "processing_done", "id": "a", "result": result}]
    coordinator.poll()
    state_reply(coordinator, "a", "verified", result)
    coordinator.worker.events = [{"kind": "processing_error", "id": "b", "message": "disk full", "cancelled": False}]
    coordinator.poll()
    state_reply(coordinator, "b", "error", error="disk full")
    panel = ExportStatusPanel()
    panel.cancel_requested.connect(coordinator.cancel_exports)
    panel.apply(coordinator.export_progress.snapshot())
    panel.cancel.click()
    assert coordinator.worker.cancel.is_set()
    coordinator.worker.events = [{"kind": "processing_error", "id": "c", "message": "cancelled", "cancelled": True}]
    coordinator.poll()
    state_reply(coordinator, "c", "cancelled")
    state = coordinator.export_progress.snapshot()
    assert state["state"] == "partial" and not coordinator.export_busy
    assert (state["verified"], state["failed"], state["cancelled"]) == (1, 1, 1)
    assert state["paths"] == [result["video_path"]] and state["error"] == "disk full"
    panel.apply(state)
    assert "частично" in panel.title.text()
    panel.close()


@pytest.mark.qt
def test_prepare_or_commit_failure_is_visible_and_does_not_claim_success(qapp, tmp_path):
    from freestyle_video_player.ui.export_status import ExportStatusPanel
    coordinator = ProcessingCoordinator(Clips(tmp_path))
    request = coordinator.export(["a"], tmp_path)
    reply(coordinator, request, error="Заполните каякера и элемент")
    panel = ExportStatusPanel()
    panel.apply(coordinator.export_progress.snapshot())
    assert "Ошибка" in panel.title.text() and "каякера" in panel.status.text()
    assert "не экспортирован" in panel.summary.text() and not panel.open_folder.isEnabled()
    coordinator.worker = Worker()
    request = coordinator.export(["a"], tmp_path)
    reply(coordinator, request, [{"id": "job-a"}])
    coordinator.poll()
    coordinator.worker.events = [{"kind": "processing_done", "id": "job-a", "result": {"video_path": str(tmp_path / "a.mp4")}}]
    coordinator.poll()
    request = next(key for key, value in coordinator._export_updates.items() if value == ("job-a", "verified"))
    reply(coordinator, request, error="Не удалось сохранить статус в библиотеке")
    panel.apply(coordinator.export_progress.snapshot())
    assert coordinator.export_progress.state == "error" and not coordinator.export_busy
    assert "Ошибка" in panel.title.text() and "библиотеке" in panel.status.text()
    assert not panel.open_folder.isEnabled()
    panel.close()


@pytest.mark.qt
def test_open_export_folder_uses_local_path_with_spaces_and_cyrillic(qapp, tmp_path, monkeypatch):
    from freestyle_video_player.application.export_progress import ExportProgress
    from freestyle_video_player.ui.export_status import ExportStatusPanel
    root = tmp_path / "Клипы день 1"
    root.mkdir()
    progress = ExportProgress(["clip"], root)
    progress.prepared([{"id": "job"}])
    progress.receipt({"id": "job", "state": "verified", "result": {"video_path": str(root / "video.mp4")}})
    opened = []
    monkeypatch.setattr("freestyle_video_player.ui.export_status.QDesktopServices.openUrl", lambda url: opened.append(url.toLocalFile()) or True)
    panel = ExportStatusPanel()
    panel.apply(progress.snapshot())
    panel.open_folder.click()
    assert [Path(value) for value in opened] == [root]
    panel.close()
