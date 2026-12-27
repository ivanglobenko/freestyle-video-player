"""Exercise the file picker through the real metadata worker and dialog."""

from pathlib import Path
import shutil
import time

import pytest

from freestyle_video_player.ui.multicam_dialogs import CameraFilesDialog


def wait_dialog(qapp, dialog):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        qapp.processEvents()
        dialog.poll()
        if not dialog.pending:
            return
        time.sleep(.005)
    raise AssertionError(dialog.status.text())


@pytest.mark.qt
@pytest.mark.parametrize("source_name", ["cfr25_lossless.mkv", "cfr60_bframes.mp4", "mp4-and-ts"])
def test_picker_loads_both_cameras_from_desktop_with_spaces_and_unicode(qapp, authored_media, tmp_path, monkeypatch, source_name):
    from PySide6.QtWidgets import QFileDialog, QPushButton

    desktop = tmp_path / "Рабочий стол" / "Тренировка две камеры"
    desktop.mkdir(parents=True)
    if source_name == "mp4-and-ts":
        import av
        paths = [desktop / "Камера 1 часть 01.mp4", desktop / "Камера 2 часть 01.ts"]
        shutil.copyfile(authored_media / "cfr60_bframes.mp4", paths[0])
        with av.open(str(paths[0])) as source, av.open(str(paths[1]), "w", format="mpegts") as target:
            video = source.streams.video[0]
            output = target.add_stream_from_template(video)
            for packet in source.demux(video):
                if packet.dts is not None:
                    packet.stream = output
                    target.mux(packet)
    else:
        paths = [desktop / (name + Path(source_name).suffix) for name in ("Камера 1 часть 01", "Камера 2 часть 01")]
        for path in paths:
            shutil.copyfile(authored_media / source_name, path)
    choices = iter([([str(path)], "") for path in paths])
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *args, **kwargs: next(choices))
    dialog = CameraFilesDialog(None)
    dialog.show()
    saved = []
    dialog.save_requested.connect(saved.append)
    try:
        from freestyle_video_player.application.i18n import tr
        add_buttons = [button for button in dialog.findChildren(QPushButton) if button.text() == str(tr("Добавить файлы…"))]
        assert len(add_buttons) == 2
        add_buttons[0].click()
        add_buttons[1].click()
        assert [files.count() for files in dialog.lists] == [1, 1]
        assert not dialog.ready()
        wait_dialog(qapp, dialog)
        assert [files.count() for files in dialog.lists] == [1, 1], dialog.status.text()
        assert [dialog.items(camera)[0]["path"] for camera in (0, 1)] == list(map(str, paths))
        dialog.save()
        assert len(saved) == 1, dialog.status.text()
        assert [track["parts"][0]["path"] for track in saved[0]["tracks"]] == list(map(str, paths))
    finally:
        dialog.reject()


@pytest.mark.qt
def test_bad_ts_keeps_its_name_and_error_until_removed_or_retried(qapp, authored_media, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QDialogButtonBox

    video, broken = tmp_path / "Камера 1.mp4", tmp_path / "Камера 2 плохая.ts"
    shutil.copyfile(authored_media / "cfr60_bframes.mp4", video)
    broken.write_bytes(b"not a transport stream")
    dialog = CameraFilesDialog(None)
    dialog.show()
    saved = []
    dialog.save_requested.connect(saved.append)
    try:
        assert not dialog.buttons.button(QDialogButtonBox.StandardButton.Save).isEnabled()
        dialog.add_paths(0, [video])
        dialog.add_paths(1, [broken])
        wait_dialog(qapp, dialog)
        assert [files.count() for files in dialog.lists] == [1, 1]
        assert dialog.items(0)[0].get("duration")
        error = dialog.status.text()
        assert broken.name in error and "Камера 2" in error
        assert dialog.items(1)[0]["_error"]
        assert not dialog.buttons.button(QDialogButtonBox.StandardButton.Save).isEnabled()
        dialog.save()
        assert not saved and dialog.status.text() == error
        # Retry the exact retained path after restoring a valid stream.
        shutil.copyfile(video, broken)
        dialog.retry_files(1)
        wait_dialog(qapp, dialog)
        assert dialog.ready(), dialog.status.text()
        dialog.save()
        assert len(saved) == 1
        assert all(not any(key.startswith("_") for key in track["parts"][0]) for track in saved[0]["tracks"])
    finally:
        dialog.reject()


@pytest.mark.qt
def test_worker_start_failure_keeps_selection_and_can_retry(qapp, authored_media, tmp_path, monkeypatch):
    from freestyle_video_player.ui import multicam_dialogs

    path = tmp_path / "Файл на рабочем столе.mp4"
    shutil.copyfile(authored_media / "cfr60_bframes.mp4", path)
    real_service = multicam_dialogs.WorkerService
    def fail_start(*args, **kwargs):
        raise OSError("worker start failed")
    monkeypatch.setattr(multicam_dialogs, "WorkerService", fail_start)
    dialog = CameraFilesDialog(None)
    dialog.show()
    try:
        dialog.add_paths(0, [path])
        assert dialog.items(0)[0]["path"] == str(path)
        assert path.name in dialog.status.text() and "worker start failed" in dialog.status.text()
        assert not dialog.pending and not dialog.ready()
        monkeypatch.setattr(multicam_dialogs, "WorkerService", real_service)
        dialog.retry_files(0)
        wait_dialog(qapp, dialog)
        assert dialog.items(0)[0].get("duration"), dialog.status.text()
        dialog.add_paths(1, [path])
        wait_dialog(qapp, dialog)
        assert dialog.ready(), dialog.status.text()
    finally:
        dialog.reject()


@pytest.mark.qt
def test_unresponsive_reader_times_out_without_losing_selected_paths(qapp, tmp_path, monkeypatch):
    from freestyle_video_player.ui import multicam_dialogs
    clock = [10.]
    monkeypatch.setattr(multicam_dialogs, "monotonic", lambda: clock[0])
    class StalledReader:
        reported_dead = False
        closed = False
        def __init__(self, *args):
            pass
        def request(self, message):
            pass
        def poll(self):
            return []
        def close(self):
            self.closed = True
    monkeypatch.setattr(multicam_dialogs, "WorkerService", StalledReader)
    dialog = CameraFilesDialog(None)
    try:
        paths = [tmp_path / "Camera one.mp4", tmp_path / "Camera two.ts"]
        for camera, path in enumerate(paths):
            dialog.add_paths(camera, [path])
        reader = dialog.worker
        clock[0] += 61
        dialog.poll()
        assert reader.closed and not dialog.pending
        assert [dialog.items(camera)[0]["path"] for camera in (0, 1)] == list(map(str, paths))
        assert "60" in dialog.status.text() and not dialog.ready()
        dialog.save()
        assert "60" in dialog.status.text()
    finally:
        dialog.reject()


@pytest.mark.media
def test_ts_with_missing_stream_duration_uses_container_duration_without_full_decode(tmp_path, monkeypatch):
    import av
    from fractions import Fraction
    from types import SimpleNamespace
    from frame_oracle import picture
    from freestyle_video_player.workers.multicam import probe_recording

    path = tmp_path / "Камера с длинным таймкодом.ts"
    with av.open(str(path), "w", format="mpegts") as target:
        stream = target.add_stream("libx264", rate=25)
        stream.width, stream.height, stream.pix_fmt = 320, 180, "yuv420p"
        stream.time_base = stream.codec_context.time_base = Fraction(1, 90000)
        stream.options = {"bf": "0", "g": "12", "preset": "ultrafast"}
        for index in range(150):
            frame = av.VideoFrame.from_image(picture(index))
            frame.pts, frame.time_base = 3600 * 90000 + index * 3600, Fraction(1, 90000)
            for packet in stream.encode(frame):
                target.mux(packet)
        for packet in stream.encode():
            target.mux(packet)
    real_open, decoded = av.open, []
    class MissingDurationStream:
        duration = None
        def __init__(self, stream):
            self.stream = stream
        def __getattr__(self, name):
            return getattr(self.stream, name)
    class MissingDurationContainer:
        def __init__(self, *args, **kwargs):
            self.container = real_open(*args, **kwargs)
            self.streams = SimpleNamespace(video=[MissingDurationStream(self.container.streams.video[0])])
        def __getattr__(self, name):
            return getattr(self.container, name)
        def __enter__(self):
            return self
        def __exit__(self, *args):
            self.container.close()
        def seek(self, *args, stream, **kwargs):
            return self.container.seek(*args, stream=stream.stream, **kwargs)
        def decode(self, stream):
            for frame in self.container.decode(stream.stream):
                decoded.append(frame.pts)
                yield frame
    monkeypatch.setattr(av, "open", MissingDurationContainer)
    info = probe_recording(path)
    assert info["duration"] == [6, 1]
    assert not decoded, "Reading a declared TS duration must not decode the recording"


@pytest.mark.qt
def test_replacing_every_camera_file_starts_a_new_session(qapp, authored_media, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    old, new, more = (tmp_path / name for name in ("Старая.mp4", "Новая.mp4", "Старая часть 2.mp4"))
    for path in (old, new, more):
        shutil.copyfile(authored_media / "cfr60_bframes.mp4", path)
    choices = iter([([str(old)], ""), ([str(new)], ""), ([str(more)], "")])
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *args, **kwargs: next(choices))

    def edit(project, change):
        dialog = CameraFilesDialog(project)
        saved = []
        dialog.save_requested.connect(saved.append)
        try:
            change(dialog)
            wait_dialog(qapp, dialog)
            dialog.save()
            assert len(saved) == 1, dialog.status.text()
            return saved[0]
        finally:
            dialog.reject()

    first = edit(None, lambda dialog: dialog.add_files(0))
    session = {**first, "id": "old-session", "name": "Моя тренировка", "position": [5, 1]}

    def replace(dialog):
        dialog.lists[0].selectAll()
        dialog.remove_files(0)
        dialog.add_files(0)
    replaced = edit(session, replace)
    assert "id" not in replaced and "position" not in replaced
    assert [part["path"] for part in replaced["tracks"][0]["parts"]] == [str(new)]
    assert replaced["name"] == new.name  # the old session's name stays with it

    extended = edit(session, lambda dialog: dialog.add_files(0))
    assert extended["id"] == "old-session" and len(extended["tracks"][0]["parts"]) == 2
