import time

import pytest

from freestyle_video_player.ui.review_widgets import CARD_ROLE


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
def test_real_clip_store_and_previews_through_offscreen_ui(qapp, authored_media, tmp_path, description):
    from freestyle_video_player.ui.window import PlayerWindow

    from conftest import FakePlayer
    from test_multicam_ui import settle

    window = PlayerWindow(tmp_path, show_onboarding=False, backend_factory=FakePlayer)
    window.show()
    try:
        window.open_videos([authored_media / "vfr_lossless.mkv"])
        pump(qapp, window, lambda: window._multicam_window and window._multicam_window.project
             and window._multicam_window._native_single and not window._multicam_window.pending)
        review = window._multicam_window
        review.auto_voice.setChecked(False)
        review.seek(.6)
        settle(review.controller, review.ports)
        review.mark_toggle()
        pump(qapp, window, lambda: not review.pending)
        review.seek(2)
        settle(review.controller, review.ports)
        review.mark_toggle()
        pump(qapp, window, lambda: review.cuts.count() == 1 and not review.cuts.item(0).icon().isNull())
        assert not list((window.clip_feature.root / "cache/frame-index").glob("*.bin"))
        from note_panel_helpers import open_panel, save_panel
        panel = open_panel(qapp, window, review)
        text = "Иван, правый панам" + (", " + description if description else "")
        panel.text.setPlainText(text)
        panel.parse()
        assert panel.athlete.text() == "Иван"
        assert panel.trick.text() == "Пан Ам"  # the notes language follows the Russian interface
        assert panel.direction_buttons["right"].isChecked()
        assert panel.description.toPlainText() == description
        # A required trick no longer blocks saving: the draft is kept, the card stays unfilled.
        panel.trick.clear()
        save_panel(qapp, window, panel)
        assert panel.unfilled.isVisible() and "трюк" in panel.unfilled.text()
        pump(qapp, window, lambda: review.cuts.item(0).data(CARD_ROLE)[3])
        panel.trick.setText("Pan Am")
        save_panel(qapp, window, panel)
        pump(qapp, window, lambda: "Pan Am" in review.cuts.item(0).text() and not review.cuts.item(0).data(CARD_ROLE)[3])
        review.action_buttons["undo"].click()  # back to the saved draft without the trick
        pump(qapp, window, lambda: not review.pending and review.project["cuts"][0]["clip"]["note"]["edited_text"] == text)
        assert review.cuts.count() == 1 and "Pan Am" not in review.cuts.item(0).text()
        pump(qapp, window, lambda: panel.trick.text() == "")
        panel.close_panel()
        review.action_buttons["delete"].click()
        pump(qapp, window, lambda: not review.pending and review.cuts.count() == 0)
        review.action_buttons["undo"].click()
        pump(qapp, window, lambda: not review.pending and review.cuts.count() == 1)
    finally:
        finish(qapp, window)


@pytest.mark.qt
def test_missing_source_keeps_clips_visible_at_startup(qapp, library, authored_media, monkeypatch):
    from pathlib import Path
    from PySide6.QtWidgets import QFileDialog
    from conftest import FakePlayer
    from freestyle_video_player.ui.window import PlayerWindow
    from test_library import create

    repository, snapshot, metadata = library
    clip = create(repository)["clips"][0]
    source_path = snapshot["source"]["path"]
    repository.connection.execute("UPDATE sessions SET path=?", (source_path + ".missing",))
    root = repository.root
    repository.close()
    window = PlayerWindow(root.parent, show_onboarding=False, backend_factory=FakePlayer)
    window.show()
    try:
        pump(qapp, window, lambda: window._multicam_window and window._multicam_window.cuts.count() == 1)
        review = window._multicam_window
        assert "недоступен" in window.statusBar().currentMessage()
        assert review.legacy_source["path"].endswith(".missing") and not review.can_mark()
        pump(qapp, window, lambda: review.relink_button.isVisible())
        replacement = authored_media / "cfr25_lossless.mkv"
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(replacement), ""))
        review.relink_button.click()
        pump(qapp, window, lambda: "отличается" in window.statusBar().currentMessage())
        assert not review.project and review.cuts.count() == 1
        replacement = Path(source_path)
        review.relink_button.click()
        pump(qapp, window, lambda: review.project and not review.pending)
        assert review.project["cuts"][0]["clip"]["id"] == clip["id"]
        assert review.project["tracks"][0]["parts"][0]["path"] == source_path
    finally:
        finish(qapp, window)
