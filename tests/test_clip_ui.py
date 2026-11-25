import time

import pytest


def pump(qapp, window, predicate, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qapp.processEvents()
        window._tick()
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError(window.statusBar().currentMessage())


def finish(qapp, window):
    window.close()
    pump(qapp, window, lambda: window._clip_close_ready)
    qapp.processEvents()


@pytest.mark.qt
@pytest.mark.parametrize("description", ["у Петра левый луп был лучше", ""])
def test_real_clip_store_and_previews_through_offscreen_ui(qapp, fake_player, authored_media, tmp_path, description):
    from freestyle_video_player.ui.window import PlayerWindow

    window = PlayerWindow(tmp_path, show_onboarding=False, backend_factory=lambda *args, **kwargs: fake_player, unified=False)
    window.show()
    try:
        window.open_media(authored_media / "vfr_lossless.mkv")
        fake_player.ready()
        pump(qapp, window, lambda: window.clip_feature.snapshot and window.clip_feature.metadata and
             window.clip_feature.metadata.get("sha256"))
        window.auto_voice.setChecked(False)
        window.controller.state.position = 0.6
        window.clip_action("mark_toggle")
        window.controller.state.position = 2
        window.clip_action("mark_toggle")
        pump(qapp, window, lambda: window.clip_panel.list.count() == 1 and
             window.clip_feature.snapshot["clips"][0]["thumbnail_path"])
        assert "Границы уточняются" not in window.clip_panel.list.item(0).text()
        assert window.clip_feature.metadata["frame_count"] == 0
        assert window.clip_panel.edit_button.text() == "Заметка…"
        window.open_note(window.clip_feature.snapshot["clips"][0])
        pump(qapp, window, lambda: window._note_dialog is not None)
        dialog = window._note_dialog
        dialog.text.setPlainText("Иван, правый панам" + (", " + description if description else ""))
        dialog.parse()
        assert dialog.athlete.text() == "Иван"
        assert dialog.trick.text() == "Pan Am"
        assert dialog.direction.currentData() == "right"
        assert dialog.description.toPlainText() == description
        dialog.trick.clear()
        dialog.save()
        assert not dialog.saving and "Укажите трюк" in dialog.status.text()
        dialog.trick.setText("Pan Am")
        dialog.save()
        pump(qapp, window, lambda: window._note_dialog is None)
        window.clip_action("undo")
        pump(qapp, window, lambda: not window.clip_feature.snapshot["clips"][0]["note"]["edited_text"])
        assert window.clip_panel.list.count() == 1
    finally:
        finish(qapp, window)


@pytest.mark.qt
def test_missing_source_keeps_clips_visible_at_startup(qapp, fake_player, library):
    from freestyle_video_player.ui.window import PlayerWindow
    from test_library import create

    repository, snapshot, metadata = library
    create(repository)
    source_path = snapshot["source"]["path"]
    # Simulate an unavailable path in a private test library, without moving shared media.
    repository.connection.execute("UPDATE sessions SET path=?", (source_path + ".missing",))
    root = repository.root
    repository.close()
    window = PlayerWindow(root.parent, show_onboarding=False, backend_factory=lambda *args, **kwargs: fake_player, unified=False)
    window.show()
    try:
        pump(qapp, window, lambda: window.clip_panel.list.count() == 1)
        assert "недоступен" in window.clip_panel.state.text()
        assert window.file_label.isHidden()
        assert window.file_queue.count() == 1 and window.file_queue.currentText().endswith(".missing")
        assert not window.mark_in_button.isEnabled()
        assert window.clip_panel.relink_button.isEnabled()
    finally:
        finish(qapp, window)
