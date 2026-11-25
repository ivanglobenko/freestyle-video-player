import pytest

from freestyle_video_player.adapters.library import Library
from freestyle_video_player.application.settings import DEFAULT_SHORTCUTS
from test_clip_ui import finish, pump


@pytest.mark.qt
def test_first_run_tour_highlights_controls_uses_saved_keys_and_can_be_replayed(qapp, fake_player, tmp_path):
    from freestyle_video_player.ui.window import PlayerWindow
    from conftest import FakePlayer
    seed = Library(tmp_path / "Library")
    seed.save_shortcuts(dict(DEFAULT_SHORTCUTS, retro="F6"))
    seed.close()
    window = PlayerWindow(tmp_path, backend_factory=lambda *a, **kw: fake_player, unified=False)
    window.show()
    try:
        pump(qapp, window, lambda: window._onboarding_dialog is not None)
        dialog = window._onboarding_dialog
        assert window.open_button.property("tourTarget")
        assert "1 ИЗ 6" in dialog.counter.text()
        assert not dialog.back.isEnabled()
        dialog.next.click()
        assert not window.open_button.property("tourTarget")
        assert window.processing_label.property("tourTarget")
        assert "0,5" in dialog.body.text()
        dialog.next.click()
        assert window.activity_mode.property("tourTarget")
        assert "воспроизведение" in dialog.body.text()
        dialog.back.click()
        assert not window.activity_mode.property("tourTarget")
        dialog.next.click()
        dialog.next.click()
        assert "F6" in dialog.keys.text() and window.retro_button.property("tourTarget")
        dialog.next.click()
        assert "F8" in dialog.keys.text() and window.clip_panel.record_button.property("tourTarget")
        dialog.next.click()
        assert window.clip_panel.export_button.property("tourTarget")
        assert "Экспорт завершён" in dialog.body.text()
        assert dialog.next.text() == "Начать работу"
        dialog.next.click()
        pump(qapp, window, lambda: window._onboarding_dialog is None and window._onboarding_seen)
        assert not window.clip_panel.export_button.property("tourTarget")
        assert not window.voice.busy and window.processing.export_progress is None
        assert window.activity_mode.currentData() == "normal"
    finally:
        finish(qapp, window)
    restarted = PlayerWindow(tmp_path, backend_factory=lambda *a, **kw: FakePlayer(), unified=False)
    restarted.show()
    try:
        pump(qapp, restarted, lambda: restarted.clip_feature.ready)
        qapp.processEvents()
        assert restarted._onboarding_seen and restarted._onboarding_dialog is None
        restarted.help_menu.actions()[0].trigger()
        assert restarted._onboarding_dialog is not None
        restarted._onboarding_dialog.later.click()
        assert restarted._onboarding_dialog is None
        assert not restarted.open_button.property("tourTarget")
        restarted.show_onboarding()
        restarted.toggle_fullscreen()
        qapp.processEvents()
        assert restarted._onboarding_dialog is None and restarted.isFullScreen()
        assert not restarted.open_button.property("tourTarget")
        restarted.toggle_fullscreen()
    finally:
        finish(qapp, restarted)


@pytest.mark.qt
def test_closing_window_during_tour_saves_first_run_state(qapp, fake_player, tmp_path):
    from freestyle_video_player.ui.window import PlayerWindow
    window = PlayerWindow(tmp_path, backend_factory=lambda *a, **kw: fake_player, unified=False)
    window.show()
    pump(qapp, window, lambda: window._onboarding_dialog is not None)
    finish(qapp, window)
    library = Library(tmp_path / "Library")
    try:
        assert library.startup()["onboarding_version"] == 1
    finally:
        library.close()


@pytest.mark.qt
def test_settings_dialog_controls_manual_validation_and_default_name(qapp, fake_player, authored_media, tmp_path):
    from freestyle_video_player.ui.window import PlayerWindow
    window = PlayerWindow(tmp_path, show_onboarding=False, backend_factory=lambda *a, **kw: fake_player, unified=False)
    window.show()
    try:
        window.open_media(authored_media / "vfr_lossless.mkv")
        fake_player.ready()
        pump(qapp, window, lambda: window.clip_feature.snapshot is not None)
        window.note_settings_action.trigger()
        settings = window._note_settings_dialog
        settings.require_trick.setChecked(False)
        settings.require_description.setChecked(True)
        settings.default_athlete.setText(" ")
        settings.save()
        assert not settings.saving and "имя по умолчанию" in settings.status.text()
        settings.default_athlete.setText("Гость")
        settings.save()
        pump(qapp, window, lambda: window._note_settings_dialog is None)
        assert window.voice.note_settings == {"require_trick": False, "require_description": True, "default_athlete": "Гость"}
        window.auto_voice.setChecked(False)
        window.controller.state.position = .6
        window.clip_action("mark_in")
        window.controller.state.position = 2
        window.clip_action("mark_out")
        pump(qapp, window, lambda: window.clip_panel.list.count() == 1 and not window.clip_feature.pending_user)
        window.open_note(window.clip_feature.snapshot["clips"][0])
        pump(qapp, window, lambda: window._note_dialog is not None)
        dialog = window._note_dialog
        assert "необязательно" in dialog.trick_label.text()
        assert dialog.description_label.text() == "Описание *"
        assert dialog.athlete.text() == "Гость"
        dialog.save()
        assert not dialog.saving and "Укажите описание" in dialog.status.text()
        dialog.athlete.clear()
        dialog.description.setPlainText("Хороший вылет")
        dialog.save()
        pump(qapp, window, lambda: window._note_dialog is None and not window.voice.requests)
        window.open_note(window.clip_feature.snapshot["clips"][0])
        pump(qapp, window, lambda: window._note_dialog is not None)
        assert window._note_dialog.athlete.text() == "Гость"
        assert window._note_dialog.trick.text() == ""
        window._note_dialog.reject()
    finally:
        finish(qapp, window)
