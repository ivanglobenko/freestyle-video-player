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
def test_real_clip_store_and_previews_through_offscreen_ui(qapp, fake_player, authored_media, tmp_path):
    from freestyle_video_player.ui.window import PlayerWindow

    window = PlayerWindow(tmp_path, backend_factory=lambda *args, **kwargs: fake_player)
    window.show()
    try:
        window.open_media(authored_media / "vfr_lossless.mkv")
        fake_player.ready()
        pump(qapp, window, lambda: window.clip_feature.snapshot and window.clip_feature.metadata and
             window.clip_feature.metadata.get("sha256"))
        window.controller.state.position = 0.6
        window.clip_action("mark_toggle")
        window.controller.state.position = 2
        window.clip_action("mark_toggle")
        pump(qapp, window, lambda: window.clip_panel.list.count() == 1 and
             window.clip_feature.snapshot["clips"][0]["thumbnail_path"])
        clip = window.clip_feature.snapshot["clips"][0]
        original = clip["bounds"]
        window.edit_clip(clip)
        editor = window._clip_editor
        pump(qapp, window, lambda: editor.images_ready)
        assert editor.views[0].image is not None and editor.views[1].image is not None
        assert editor.save_button.isEnabled()
        editor.step(0, 1)
        assert not editor.save_button.isEnabled()
        pump(qapp, window, lambda: editor.images_ready)
        editor.save()
        assert editor.saving
        editor.reject()
        assert editor.isVisible()
        pump(qapp, window, lambda: window._clip_editor is None)
        assert window.clip_feature.snapshot["clips"][0]["bounds"]["start"]["display_ordinal"] == 5
        window.clip_action("undo")
        pump(qapp, window, lambda: window.clip_feature.snapshot["clips"][0]["bounds"] == original)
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
    window = PlayerWindow(root.parent, backend_factory=lambda *args, **kwargs: fake_player)
    window.show()
    try:
        pump(qapp, window, lambda: window.clip_panel.list.count() == 1)
        assert "недоступен" in window.clip_panel.state.text()
        assert not window.mark_in_button.isEnabled()
        assert window.clip_panel.relink_button.isEnabled()
    finally:
        finish(qapp, window)
