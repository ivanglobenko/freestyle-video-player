"""One window: a recording opens as a one-camera session; a second camera is added in place."""

from fractions import Fraction
from pathlib import Path
import shutil

import pytest

from conftest import FakePlayer
from test_clip_ui import finish, pump
from test_multicam_ui import settle


@pytest.fixture
def unified(qapp, tmp_path):
    from freestyle_video_player.ui.window import PlayerWindow
    players = []

    def factory(*args, **kwargs):
        player = FakePlayer()
        players.append(player)
        return player

    owner = PlayerWindow(tmp_path / "profile", show_onboarding=False, backend_factory=factory)
    owner.show()
    pump(qapp, owner, lambda: owner._multicam_window is not None and owner._multicam_window.controller is not None
         and not owner._multicam_window.pending)
    owner.auto_voice.setChecked(False)
    try:
        yield owner, owner._multicam_window, players
    finally:
        review = owner._multicam_window
        if review:
            review._failed_save = False
        finish(qapp, owner)


def opened(review):
    return review.project is not None and not review.pending and not review.reader.busy


@pytest.mark.qt
@pytest.mark.media
def test_recording_opens_as_one_camera_session_then_second_camera_is_added(qapp, unified, authored_media, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QDialogButtonBox, QFileDialog
    owner, review, players = unified
    assert owner.pages.currentWidget() is review
    assert owner.clip_dock.isHidden() and not owner.buttons["play_pause"].isVisible() and owner.multicam_button is None
    first = tmp_path / "training.mkv"
    shutil.copyfile(authored_media / "cfr25_lossless.mkv", first)
    owner.open_videos([first])
    pump(qapp, owner, lambda: opened(review))
    assert review.cameras == 1 and review.project["name"] == "training.mkv"
    assert review.two_views.isVisible() and review.files_button.text() == "Выбрать файлы…"
    assert not review.align_button.isVisible() and not review.remove_camera_button.isVisible()
    settle(review.controller, review.ports)
    assert review.controller.preview_cameras == (0,)

    review.seek(.4)
    settle(review.controller, review.ports)
    review.mark_in()
    pump(qapp, owner, lambda: not review.pending)
    review.seek(1.2)
    settle(review.controller, review.ports)
    review.mark_out()
    pump(qapp, owner, lambda: review.cuts.count() == 1 and not review.pending)
    assert len(review.project["cuts"][0]["spans"]) == 1
    assert "Два ракурса" not in review.cuts.item(0).text()
    assert owner.statusBar().currentMessage() == "Фрагмент сохранён"

    pump(qapp, owner, lambda: not review.cuts.item(0).icon().isNull())
    thumbnail = Path(review.project["cuts"][0]["clip"]["thumbnail_path"])
    assert thumbnail.is_file() and thumbnail.parent == owner.clip_feature.root / "assets/thumbnails"
    import av
    from PIL import Image

    with av.open(str(first)) as source, Image.open(thumbnail) as image:
        frame = next(frame for frame in source.decode(video=0) if frame.pts * frame.time_base >= Fraction(2, 5))
        assert image.convert("RGB").tobytes() == frame.to_image().tobytes()
    assert not list((owner.clip_feature.root / "cache/frame-index").glob("*.bin"))

    primary = review.controller.controllers[0]
    settle(review.controller, review.ports)  # stepping waits for the primary camera's frame
    review.step(1)
    assert ("command", primary.state.generation, ("frame-step",)) in review.ports[0].calls

    second = tmp_path / "camera-2.mkv"
    shutil.copyfile(authored_media / "cfr25_lossless.mkv", second)
    owner.voice.state = "preparing"  # busy: the button explains instead of doing nothing
    review.two_views.click()
    assert review.files_dialog is None and "голосовой заметки" in review.statusBar().currentMessage()
    owner.voice.state = "idle"
    review.two_views.click()
    dialog = review.files_dialog
    review.two_views.click()  # a second click reuses the open dialog
    assert review.files_dialog is dialog
    dialog.add_paths(1, [second])
    pump(qapp, owner, lambda: not dialog.pending)
    dialog.auto.setChecked(False)
    dialog.buttons.button(QDialogButtonBox.StandardButton.Save).click()
    pump(qapp, owner, lambda: review.cameras == 2 and not review.pending)
    assert review.align_button.isVisible() and review.remove_camera_button.isVisible() and review.two_views.isChecked()
    assert len(review.project["cuts"]) == 1 and len(review.project["cuts"][0]["spans"]) == 1
    two_camera_id = review.project["id"]

    pump(qapp, owner, lambda: not review._native_single and review.in_button.isEnabled())
    settle(review.controller, review.ports)
    review.seek(.6)
    settle(review.controller, review.ports)
    review.in_button.click()
    pump(qapp, owner, lambda: not review.pending)
    review.seek(1.4)
    settle(review.controller, review.ports)
    pump(qapp, owner, lambda: review.out_button.isEnabled() and not review.pending)
    review.out_button.click()
    pump(qapp, owner, lambda: review.cuts.count() == 2 and not review.pending)

    service = owner.clip_feature.repository
    service.executor.submit(lambda: service.library.save_note_settings({"require_trick": False})).result(5)
    export_root = tmp_path / "exports"
    export_root.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(export_root))
    review.cuts.clearSelection()
    review.export_all_action.trigger()
    pump(qapp, owner, lambda: len(list(export_root.rglob("*.mp4"))) == 3 and not owner.processing.export_busy, timeout=60)
    outputs = [path.stem for path in export_root.rglob("*.mp4")]
    assert sum("_cam1" in name for name in outputs) == sum("_cam2" in name for name in outputs) == 1

    other = tmp_path / "other.mkv"
    shutil.copyfile(authored_media / "cfr25_lossless.mkv", other)
    owner.open_videos([other])
    pump(qapp, owner, lambda: opened(review) and review.project["name"] == "other.mkv")
    assert review.cameras == 1 and review.project["id"] != two_camera_id
    pump(qapp, owner, lambda: review.sessions.count() == 2)
    review.adjacent_session(-1)
    pump(qapp, owner, lambda: opened(review) and review.project["id"] == two_camera_id)
    review.adjacent_session(1)
    pump(qapp, owner, lambda: opened(review) and review.project["name"] == "other.mkv")
    owner.open_videos([first])
    pump(qapp, owner, lambda: opened(review) and review.project["id"] == two_camera_id)
    assert review.cameras == 2 and review.cuts.count() == 2 and review.sessions.count() == 2
    pump(qapp, owner, lambda: all(not review.cuts.item(i).icon().isNull() for i in range(2)))
    assert thumbnail in [Path(cut["clip"]["thumbnail_path"]) for cut in review.project["cuts"]]


@pytest.mark.qt
def test_shortcuts_and_menu_actions_reach_the_review_area(qapp, unified):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    owner, review, players = unified
    assert not owner._shortcuts
    assert review.transport_buttons["step_back"].toolTip().startswith("Предыдущий кадр")
    owner.show_onboarding()
    dialog = owner._onboarding_dialog
    try:
        dialog.go(3)
        assert review.in_button.property("tourTarget") and review.retro_button.property("tourTarget")
        dialog.go(0)
        # The sessions list moved to «Файл → Недавние записи»; the tour points at the visible buttons.
        assert review.files_button.property("tourTarget") and review.two_views.property("tourTarget")
    finally:
        dialog.reject()
    QTest.keyClick(review.sessions, Qt.Key.Key_Space)
    assert not owner.controller.state.desired_playing


@pytest.mark.qt
@pytest.mark.media
def test_saved_thumbnail_survives_missing_recording_and_failed_thumbnail_retries(qapp, unified, authored_media, tmp_path):
    owner, review, _ = unified
    recording = tmp_path / "training.mkv"
    shutil.copyfile(authored_media / "cfr25_lossless.mkv", recording)
    owner.open_videos([recording])
    pump(qapp, owner, lambda: opened(review) and review._native_single)
    project_id = review.project["id"]
    review.create_cut([0, 1], [1, 1])
    pump(qapp, owner, lambda: review.cuts.count() == 1 and not review.cuts.item(0).icon().isNull())
    first_path = review.project["cuts"][0]["clip"]["thumbnail_path"]
    # Save the second cut in the library before taking the source offline.
    service = owner.clip_feature.repository
    service.executor.submit(service.library.create_multicam_cut, project_id, review.project, [1, 1], [2, 1]).result(5)
    moved = recording.rename(tmp_path / "offline.mkv")
    review.load_project(project_id)
    # Cards are in recording order: the first card is the first cut, its thumbnail survives.
    pump(qapp, owner, lambda: review.cuts.count() == 2 and "Миниатюра недоступна" in review.cuts.item(1).toolTip())
    assert review.cuts.item(1).icon().isNull() and not review.cuts.item(0).icon().isNull()
    assert review.project["cuts"][1]["clip"]["thumbnail_path"] == first_path
    moved.rename(recording)
    review.load_project(project_id)
    pump(qapp, owner, lambda: not review.cuts.item(1).icon().isNull())
    assert len(review.project["cuts"]) == 2


@pytest.mark.qt
@pytest.mark.media
def test_relink_camera_part_preserves_saved_pair_and_export(qapp, unified, authored_media, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    from test_multicam import real_project

    owner, review, _ = unified
    review.save_project(real_project(authored_media, tmp_path))
    sources = review.source_files
    pump(qapp, owner, lambda: review.project and not review.pending and sources.sources and not sources.queue
         and not sources.future and not sources.requests)
    project_id = review.project["id"]
    review.create_cut([1, 2], [3, 2])
    pump(qapp, owner, lambda: review.cuts.count() == 1 and not review.pending)
    cut_id = review.project["cuts"][0]["id"]
    old_path = Path(review.project["tracks"][1]["parts"][0]["path"])
    moved = old_path.rename(tmp_path / "moved.mkv")
    copy = tmp_path / "camera-copy.mkv"
    shutil.copyfile(moved, copy)
    review.load_project(project_id)
    pump(qapp, owner, lambda: review.relink_button.isVisible() and not review.pending)
    candidate = authored_media / "vfr_lossless.mkv"
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(candidate), ""))
    review.relink_button.click()
    pump(qapp, owner, lambda: "отличается" in owner.statusBar().currentMessage())
    assert review.project["tracks"][1]["parts"][0]["path"] == str(old_path)
    candidate = copy
    review.relink_button.click()
    pump(qapp, owner, lambda: review.project["tracks"][1]["parts"][0]["path"] == str(copy) and not review.pending)
    restored, = review.project["cuts"]
    assert restored["id"] == cut_id and restored["timeline"]["tracks"][1]["parts"][0]["path"] == str(copy)
    assert restored["spans"][1][0]["source"]["path"] == str(copy)
    service = owner.clip_feature.repository
    service.executor.submit(lambda: service.library.save_note_settings({"require_trick": False})).result(5)
    exports = tmp_path / "verified"
    exports.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(exports))
    review.export_all_action.trigger()
    pump(qapp, owner, lambda: owner.processing.export_progress and not owner.processing.export_busy, timeout=30)
    assert owner.processing.export_progress.state == "complete", owner.processing.export_progress.errors
    assert len(list(exports.rglob("*.mp4"))) == 2


@pytest.mark.qt
@pytest.mark.media
def test_note_dialog_moves_fragment_time_and_deletes_fragment(qapp, unified, authored_media, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    owner, review, players = unified
    source = tmp_path / "training.mkv"
    shutil.copyfile(authored_media / "cfr25_lossless.mkv", source)
    owner.open_videos([source])
    pump(qapp, owner, lambda: opened(review))
    settle(review.controller, review.ports)
    review.seek(.4)
    settle(review.controller, review.ports)
    review.mark_in()
    pump(qapp, owner, lambda: not review.pending)
    review.seek(1.2)
    settle(review.controller, review.ports)
    review.mark_out()
    pump(qapp, owner, lambda: review.cuts.count() == 1 and not review.pending)
    cut_id = review.project["cuts"][0]["id"]

    from note_panel_helpers import open_panel
    panel = open_panel(qapp, owner, review, 0)
    assert panel.cut["id"] == cut_id and panel.begin.text() == "00:00:00.400"
    panel.begin.setText("0,2")
    panel.end.setText("0:01.5")
    pump(qapp, owner, review.can_mark)
    panel.retime_from_fields("end")
    pump(qapp, owner, lambda: panel.retime_request is None and not review.pending)
    assert panel.status.text() == "Время фрагмента изменено"
    cut, = review.project["cuts"]
    assert (cut["begin"], cut["end"]) == ([1, 5], [3, 2]) and panel.end.text() == "00:00:01.500"
    assert review.cuts.item(0).text().startswith("00:00:00.200 → 00:00:01.500")

    panel.begin.setText("00:00:02")
    panel.retime_from_fields("begin")
    assert "позже начала" in panel.status.text() and panel.retime_request is None

    # With the panel open, I moves the fragment's start to the current frame.
    review.seek(.8)
    settle(review.controller, review.ports)
    pump(qapp, owner, review.can_mark)
    review.mark_in()
    pump(qapp, owner, lambda: panel.retime_request is None and not review.pending)
    assert panel.begin.text() == "00:00:00.800" and review.draft is None
    assert review.project["cuts"][0]["begin"] == [4, 5]

    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    pump(qapp, owner, review.can_mark)
    panel.delete()  # «Ещё → Удалить фрагмент с заметкой…»
    pump(qapp, owner, lambda: not panel.isVisible() and review.cuts.count() == 0 and not review.pending)
    review.undo()
    pump(qapp, owner, lambda: review.cuts.count() == 1 and not review.pending)
    review.undo()
    pump(qapp, owner, lambda: not review.pending)
    cut, = review.project["cuts"]
    assert (cut["begin"], cut["end"]) == ([1, 5], [3, 2])


@pytest.mark.qt
def test_note_settings_dialog_offers_dictation_language(qapp, unified):
    owner, review, players = unified
    owner.note_settings_action.trigger()
    settings = owner._note_settings_dialog
    assert [settings.language.itemData(i) for i in range(settings.language.count())] == ["auto", "ru", "en", "es"]
    settings.language.setCurrentIndex(settings.language.findData("en"))
    settings.save()
    pump(qapp, owner, lambda: owner._note_settings_dialog is None)
    assert owner.voice.note_settings["language"] == "en"


@pytest.mark.qt
def test_missing_model_is_offered_for_download_when_a_feature_needs_it(qapp, unified, monkeypatch, tmp_path):
    owner, review, _ = unified
    from freestyle_video_player.adapters import model_store
    started = []
    monkeypatch.setattr(owner.models, "start", lambda names, sources=None: started.append(names))
    monkeypatch.setattr(owner.models, "installed", lambda name: False)
    owner.processing.settings["model_path"] = ""
    review.start_camera_analysis(0, None)
    box = owner._model_offer
    assert box is not None and "YOLO11" in box.text()
    download = next(button for button in box.buttons() if button.text() == "Скачать")
    download.click()
    pump(qapp, owner, lambda: owner._models_dialog is not None)
    assert started == [["yolo11s-seg"]]
    owner._models_dialog.close()
    # Voice asks once a session; later notes only show the message.
    owner._models_offered.clear()
    assert not owner.need_model("whisper-small", again=False) and owner._model_offer is not None
    owner._model_offer.done(0)
    pump(qapp, owner, lambda: owner._model_offer is None)
    assert not owner.need_model("whisper-small", again=False) and owner._model_offer is None
    # A model already in the data folder is used without asking.
    folder = tmp_path / "data-models" / "yolo11s-seg"
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text("{}")
    monkeypatch.setattr(owner.models, "installed", lambda name: True)
    monkeypatch.setattr(owner.models, "root", folder.parent)
    owner.processing.settings["model_path"] = ""
    saved = []
    monkeypatch.setattr(owner, "save_processing_setting", lambda key, value: saved.append((key, value)))
    assert owner.need_model("yolo11s-seg")
    assert saved == [("model_path", str(folder))]
    assert model_store.download_size("yolo11s-seg") > 0
