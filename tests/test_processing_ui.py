import pytest

from test_clip_ui import finish, pump


@pytest.mark.qt
def test_export_from_ui_uses_spawn_and_keeps_batch_selection(qapp, authored_media, tmp_path, monkeypatch):
    import json
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QFileDialog
    from conftest import FakePlayer
    from freestyle_video_player.ui.window import PlayerWindow

    root = tmp_path / "exports"
    root.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(root))
    window = PlayerWindow(tmp_path, show_onboarding=False, backend_factory=FakePlayer)
    window.show()
    try:
        window.open_videos([authored_media / "vfr_lossless.mkv"])
        pump(qapp, window, lambda: window._multicam_window and window._multicam_window.project
             and not window._multicam_window.pending)
        review = window._multicam_window
        review.auto_voice.setChecked(False)
        for i in range(3):
            review.create_cut([i, 1], [i + 1, 1])
            pump(qapp, window, lambda: not review.pending)
        for row in (0, 2):
            review.cuts.setCurrentRow(row)
            review.action_buttons["note"].click()
            pump(qapp, window, lambda: window._note_dialog is not None)
            dialog = window._note_dialog
            assert dialog.note["clip_id"] == review.project["cuts"][row]["clip"]["id"]
            dialog.athlete.setText("Иван")
            dialog.trick.setText("Pan Am")
            dialog.save()
            pump(qapp, window, lambda: window._note_dialog is None)
        review.cuts.clearSelection()
        review.refresh_cuts()
        button = review.export_selected_action  # «Экспорт…» opens a menu with these actions
        assert not button.isEnabled() and review.export_all_action.isEnabled()
        selected = set()
        for row in (0, 2):
            item = review.cuts.item(row)
            item.setSelected(True)
            selected.add(review.cut_of(item)["id"])
        review.refresh_cuts()
        assert {review.cut_of(item)["id"] for item in review.cuts.selectedItems()} == selected
        button.trigger()
        panel = review.export_panel
        assert panel.isVisible() and "Подготовка" in panel.title.text()
        assert panel.progress.maximum() == 0 and not button.isEnabled()
        assert not review.export_all_action.isEnabled()
        pump(qapp, window, lambda: not window.processing.export_busy, timeout=30)
        assert window.processing.export_progress.state == "complete", window.processing.export_progress.errors
        pump(qapp, window, lambda: panel.progress.value() == 100)
        manifests = [json.loads(path.read_text(encoding="utf-8")) for path in
                     (root / ".freestyle/assets/exports").glob("*/manifest.json")]
        assert len(manifests) == 2 and {manifest["pair"]["id"] for manifest in manifests} == selected
        assert len(list((root / "Иван" / "Pan Am").glob("*.mp4"))) == 2
        assert "Экспорт завершён" in panel.title.text() and "2 из 2" in panel.title.text()
        assert "проверены" in panel.status.text() and panel.open_folder.isEnabled()
        assert button.isEnabled() and not list((window.clip_feature.root / "cache/frame-index").glob("*.bin"))
    finally:
        finish(qapp, window)


@pytest.mark.qt
def test_roi_preview_and_navigation_respect_draft_unknown_voice_and_manual_speed(qapp, authored_media, tmp_path):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from conftest import FakePlayer
    from test_multicam_ui import settle
    from freestyle_video_player.ui.window import PlayerWindow
    window = PlayerWindow(tmp_path, show_onboarding=False, backend_factory=FakePlayer)
    window.show()
    try:
        path = authored_media / "vfr_lossless.mkv"
        window.open_videos([path])
        pump(qapp, window, lambda: window._multicam_window and window._multicam_window.project
             and window._multicam_window._native_single and not window._multicam_window.analysis.busy
             and not window._multicam_window.pending)
        review = window._multicam_window
        settle(review.controller, review.ports)
        window.edit_analysis()
        pump(qapp, window, lambda: review.analysis_dialog and review.analysis_dialog.canvas.image is not None)
        dialog = review.analysis_dialog
        import av
        from PySide6.QtGui import QImage
        with av.open(str(path)) as container:
            expected = next(container.decode(video=0)).to_ndarray(format="rgb24")
        image = dialog.canvas.image.convertToFormat(QImage.Format.Format_RGB888)
        assert (image.width(), image.height()) == (expected.shape[1], expected.shape[0])
        assert bytes(image.constBits()) == expected.tobytes()
        canvas = dialog.canvas
        rect = canvas.image_rect()
        begin = QPoint(round(rect.left() + rect.width() * .1), round(rect.top() + rect.height() * .2))
        end = QPoint(round(rect.left() + rect.width() * .8), round(rect.top() + rect.height() * .9))
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=begin)
        QTest.mouseMove(canvas, end)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end)
        assert dialog.values()["roi"] == pytest.approx([.1, .2, .8, .9], abs=.01)
        dialog.reject()
        qapp.processEvents()
        review.timer.stop()
        review.speed.setCurrentIndex(review.speed.findData(.5))
        review.change_speed(.5)
        review.seek(1)
        settle(review.controller, review.ports)
        review.controller.play()
        review.controller.tick()
        run = {"start": 0, "covered_until": 3, "intervals": [[2, 2.5]], "unknown_intervals": []}
        review.analysis.runs[0] = [run]
        review.activity_mode.setCurrentIndex(review.activity_mode.findData("speed"))
        pump(qapp, window, lambda: not review.pending)
        review.apply_activity()
        assert review.controller.speed == 8
        review.draft = [1, 1]
        review.apply_activity()
        assert review.controller.speed == .5
        review.draft = None
        review.activity_mode.setCurrentIndex(review.activity_mode.findData("skip"))
        pump(qapp, window, lambda: not review.pending)
        run["unknown_intervals"] = [[0, 2]]
        review.apply_activity()
        assert review.controller.position < 2 and "Недостоверные" in review.activity_status.text()
        run["unknown_intervals"] = []
        review.apply_activity()
        assert review.controller.position == pytest.approx(2, abs=.01)
        review.timer.start(20)
    finally:
        finish(qapp, window)
