import pytest

from test_clip_ui import finish, pump


@pytest.mark.qt
def test_export_from_ui_uses_spawn_and_keeps_batch_selection(qapp, fake_player, authored_media, tmp_path):
    from freestyle_video_player.ui.window import PlayerWindow
    window = PlayerWindow(tmp_path, show_onboarding=False, backend_factory=lambda *a, **kw: fake_player)
    window.show()
    try:
        window.open_media(authored_media / "vfr_lossless.mkv")
        fake_player.ready()
        pump(qapp, window, lambda: window.clip_feature.metadata and window.clip_feature.metadata.get("sha256"))
        window.auto_voice.setChecked(False)
        for start, end in ((.6, 1.2), (1.3, 2.0)):
            window.controller.state.position = start
            window.clip_action("mark_in")
            window.controller.state.position = end
            window.clip_action("mark_out")
        pump(qapp, window, lambda: window.clip_panel.list.count() == 2 and not window.clip_feature.pending_user)
        for clip in window.clip_feature.snapshot["clips"]:
            window.voice.note_for_clip(clip["id"])
            pump(qapp, window, lambda: window._note_dialog is not None)
            dialog = window._note_dialog
            dialog.athlete.setText("Иван")
            dialog.trick.setText("Pan Am")
            dialog.save()
            pump(qapp, window, lambda: window._note_dialog is None)
        window.processing.save_settings({"export_root": str(tmp_path / "exports"), "model_path": ""})
        pump(qapp, window, lambda: not window.processing.requests)
        window.clip_panel.list.selectAll()
        selected = set(window.clip_panel.selected_ids())
        window.clip_feature.refresh()
        pump(qapp, window, lambda: not window.clip_feature.repository.pending)
        assert len(selected) == 2 and set(window.clip_panel.selected_ids()) == selected
        window.export_selected()
        assert not window.export_panel.isHidden()
        assert "Подготовка" in window.export_panel.title.text()
        assert window.export_panel.progress.maximum() == 0
        assert not window.clip_panel.export_button.isEnabled()
        pump(qapp, window, lambda: len(list((tmp_path / "exports").rglob("*.fvp.json"))) == 2
             and not window.processing.active and not window.processing.requests, timeout=30)
        assert len(list((tmp_path / "exports" / "Иван" / "Pan Am").glob("*.mp4"))) == 2
        assert window.clip_feature.metadata["frame_count"] == 0
        assert "Экспорт завершён" in window.export_panel.title.text()
        assert "2 из 2" in window.export_panel.title.text()
        assert "проверены" in window.export_panel.status.text()
        assert window.export_panel.progress.value() == 100
        assert window.export_panel.open_folder.isEnabled()
    finally:
        finish(qapp, window)


@pytest.mark.qt
def test_roi_preview_and_navigation_respect_draft_unknown_voice_and_manual_speed(qapp, fake_player, authored_media, tmp_path):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from freestyle_video_player.application.player import Phase
    from freestyle_video_player.ui.window import PlayerWindow
    window = PlayerWindow(tmp_path, show_onboarding=False, backend_factory=lambda *a, **kw: fake_player)
    window.show()
    try:
        window.open_media(authored_media / "vfr_lossless.mkv")
        fake_player.ready()
        pump(qapp, window, lambda: window.clip_feature.metadata and not window.processing.requests)
        window.edit_analysis()
        pump(qapp, window, lambda: window._analysis_dialog and window._analysis_dialog.canvas.image is not None)
        dialog = window._analysis_dialog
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
        state = window.controller.state
        state.position, state.phase, state.desired_playing, state.speed = 1.0, Phase.PLAYING, True, .5
        window.processing.analysis = {"start": 0, "covered_until": 7, "intervals": [[3, 5]]}
        window.activity_mode.setCurrentIndex(1)
        window._auto_hold_until = 0
        window.apply_activity_navigation()
        assert fake_player.calls[-1] == ("property", 1, "speed", 8.0)
        window.apply_activity_navigation(suspended=True)
        assert fake_player.calls[-1] == ("property", 1, "speed", .5)
        assert state.speed == .5
        window.activity_mode.setCurrentIndex(2)
        window._auto_hold_until = 0
        window.clip_feature.draft_intent = {"at": [1, 1]}
        before = len(fake_player.calls)
        window.apply_activity_navigation()
        assert len(fake_player.calls) == before
        assert "завершите фрагмент" in window.activity_status.text()
        window.clip_feature.draft_intent = None
        state.position = 8
        window.apply_activity_navigation()
        assert len(fake_player.calls) == before
        assert "не проверен" in window.activity_status.text()
        state.position = 1
        window.apply_activity_navigation()
        assert fake_player.calls[-1] == ("command", 1, ("seek", "3.000000000", "absolute+exact"))
        assert "Переход к 00:03" in window.activity_status.text()
        window.processing.analysis = None
    finally:
        finish(qapp, window)
