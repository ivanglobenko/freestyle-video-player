import pytest

from freestyle_video_player.adapters.library import Library
from freestyle_video_player.application.settings import DEFAULT_SHORTCUTS
from test_clip_ui import finish, pump
from test_multicam_ui import settle
from conftest import FakePlayer


@pytest.mark.qt
def test_first_run_tour_highlights_controls_uses_saved_keys_and_can_be_replayed(qapp, tmp_path):
    from freestyle_video_player.ui.window import PlayerWindow
    seed = Library(tmp_path / "Library")
    seed.save_shortcuts(dict(DEFAULT_SHORTCUTS, retro="F6"))
    seed.close()
    window = PlayerWindow(tmp_path, backend_factory=lambda *a, **kw: FakePlayer())
    window.show()
    try:
        pump(qapp, window, lambda: window._onboarding_dialog is not None)
        review = window._multicam_window
        dialog = window._onboarding_dialog
        # The tour points at the new controls: «Выбрать файлы…» and the menus (stage 2 of the redesign).
        assert review.files_button.property("tourTarget")
        assert "1 ИЗ 6" in dialog.counter.text()
        assert not dialog.back.isEnabled()
        dialog.next.click()
        assert not review.files_button.property("tourTarget")
        assert window.menuBar().property("tourTarget")
        assert "0,5" in dialog.body.text()
        dialog.next.click()
        assert window.menuBar().property("tourTarget")
        assert "воспроизведение" in dialog.body.text()
        dialog.back.click()
        assert window.menuBar().property("tourTarget") and "0,5" in dialog.body.text()
        dialog.next.click()
        dialog.next.click()
        assert "F6" in dialog.keys.text() and review.retro_button.property("tourTarget")
        dialog.next.click()
        assert "F8" in dialog.keys.text() and review.action_buttons["record"].property("tourTarget")
        dialog.next.click()
        assert review.action_buttons["export"].property("tourTarget")
        assert "Экспорт завершён" in dialog.body.text()
        assert dialog.next.text() == "Начать работу"
        dialog.next.click()
        pump(qapp, window, lambda: window._onboarding_dialog is None and window._onboarding_seen)
        assert not review.action_buttons["export"].property("tourTarget")
        assert not window.voice.busy and window.processing.export_progress is None
        assert review.activity_mode.currentData() == "normal"
    finally:
        finish(qapp, window)
    restarted = PlayerWindow(tmp_path, backend_factory=lambda *a, **kw: FakePlayer())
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
def test_closing_window_during_tour_saves_first_run_state(qapp, tmp_path):
    from freestyle_video_player.ui.window import PlayerWindow
    window = PlayerWindow(tmp_path, backend_factory=lambda *a, **kw: FakePlayer())
    window.show()
    pump(qapp, window, lambda: window._onboarding_dialog is not None)
    finish(qapp, window)
    library = Library(tmp_path / "Library")
    try:
        assert library.startup()["onboarding_version"] == 1
    finally:
        library.close()


@pytest.mark.qt
def test_settings_dialog_controls_manual_validation_and_default_name(qapp, authored_media, tmp_path):
    from freestyle_video_player.ui.window import PlayerWindow
    window = PlayerWindow(tmp_path, show_onboarding=False, backend_factory=lambda *a, **kw: FakePlayer())
    window.show()
    try:
        pump(qapp, window, lambda: window._multicam_window is not None and not window._multicam_window.pending)
        review = window._multicam_window
        window.open_videos([authored_media / "vfr_lossless.mkv"])
        pump(qapp, window, lambda: review.project and not review.pending)
        settle(review.controller, review.ports)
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
        assert window.voice.note_settings == {"require_trick": False, "require_description": True, "default_athlete": "Гость",
                                             "language": "auto"}
        window.auto_voice.setChecked(False)
        review.seek(.6)
        settle(review.controller, review.ports)
        # The saved settings and the opened recording finish asynchronously; a
        # mark is ignored until the review area accepts edits.
        pump(qapp, window, review.can_mark)
        review.mark_in()
        pump(qapp, window, lambda: not review.pending)
        assert review.draft is not None
        review.seek(2)
        settle(review.controller, review.ports)
        pump(qapp, window, review.can_mark)
        review.mark_out()
        pump(qapp, window, lambda: review.cuts.count() == 1 and not review.pending)
        from note_panel_helpers import open_panel, save_panel
        panel = open_panel(qapp, window, review)
        assert panel.trick_label.text() == "Трюк"
        assert panel.description_label.text() == "Описание *"
        # The default name is the field's placeholder; saving fills it in.
        assert panel.athlete.text() == "" and "Гость" in panel.athlete.placeholderText()
        assert panel.unfilled.isVisible() and "описание" in panel.unfilled.text()
        panel.description.setPlainText("Хороший вылет")
        save_panel(qapp, window, panel)
        assert not panel.unfilled.isVisible()
        panel.close_panel()
        pump(qapp, window, lambda: not window.voice.requests)
        panel = open_panel(qapp, window, review)
        assert panel.athlete.text() == "" and "Гость" in panel.athlete.placeholderText()
        assert review.project["cuts"][0]["clip"]["note"]["fields"]["athlete"] == "Гость"
        assert panel.trick.text() == ""
        panel.close_panel()
    finally:
        finish(qapp, window)
