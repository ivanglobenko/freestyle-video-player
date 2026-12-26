"""Stage 4: fullscreen shows only the picture; controls float over it on mouse movement."""
import time

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication

from test_clip_ui import pump
from test_multicam import real_project
from test_multicam_ui import camera_window, settle  # noqa: F401  (fixture)


def fullscreen(qapp, fixture, authored_media, tmp_path):
    owner, window, players = fixture
    window.auto_voice.setChecked(False)
    window.save_project(real_project(authored_media, tmp_path))
    pump(qapp, owner, lambda: window.project is not None and not window.pending and not window.analysis.busy)
    settle(window.controller, players[1:])
    window.toggle_fullscreen()
    pump(qapp, owner, lambda: window.isFullScreen())
    for _ in range(3):
        qapp.processEvents()
    pump(qapp, owner, window.can_mark)  # slower runners: entering fullscreen may still be saving the view
    return owner, window, players


def move_mouse(window):
    window._last_cursor = window._last_cursor + QPoint(5, 5) if window._last_cursor else QPoint(1, 1)
    window.update_overlays()


@pytest.mark.qt
def test_only_the_picture_until_the_mouse_moves_and_the_video_does_not_jump(qapp, camera_window, authored_media, tmp_path):
    owner, window, players = fullscreen(qapp, camera_window, authored_media, tmp_path)
    window.update_overlays()
    assert not window.fullscreen_bar.isVisible() and not window.view_bar.isVisible()
    assert not window.transport.isVisible() and not window.clip_panel.isVisible() and not owner.menuBar().isVisible()
    stage = window.stage.geometry()
    move_mouse(window)
    qapp.processEvents()
    bar = window.fullscreen_bar
    assert bar.isVisible() and window.stage.geometry() == stage  # the bar floats over the video
    assert bar.geometry().bottom() == owner.mapToGlobal(QPoint(0, owner.height() - 1)).y()
    assert bar.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    window._bar_until = time.monotonic() - 1  # 2.5 s without movement
    window.update_overlays()
    assert not bar.isVisible() and window.stage.geometry() == stage


@pytest.mark.qt
def test_bar_marks_fragment_and_opens_notes(qapp, camera_window, authored_media, tmp_path):
    owner, window, players = fullscreen(qapp, camera_window, authored_media, tmp_path)
    move_mouse(window)
    bar = window.fullscreen_bar
    bar.sync()
    assert bar.mark.text() == "Начало фрагмента" and bar.mark.key == "K" and bar.notes.key == "E"
    pump(qapp, owner, window.can_mark)
    bar.sync()  # the button is disabled while the window cannot mark
    bar.mark.click()
    bar.sync()
    assert window.draft is not None and bar.mark.text() == "Конец фрагмента"
    window.cancel_mark()
    pump(qapp, owner, window.can_mark)
    window.create_cut([1, 4], [3, 4])
    pump(qapp, owner, lambda: window.cuts.count() == 1 and not window.pending)
    window.clip_card.dismiss()
    bar.notes.click()
    pump(qapp, owner, lambda: window.note_panel.note is not None)
    window.update_overlays()
    assert window.note_panel.isVisible() and not bar.isVisible() and window.transport.isVisible()


@pytest.mark.qt
def test_card_after_a_fragment_takes_no_focus_fills_the_note_and_stays_while_used(qapp, camera_window, authored_media,
                                                                                    tmp_path, monkeypatch):
    owner, window, players = fullscreen(qapp, camera_window, authored_media, tmp_path)
    focus = QApplication.focusWidget()
    window.create_cut([1, 4], [3, 4])
    pump(qapp, owner, lambda: window.cuts.count() == 1 and not window.pending)
    card = window.clip_card
    assert card.isVisible() and "Фрагмент 1 сохранён" in card.title.text()
    assert card.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    assert not window.note_panel.isVisible()
    # Where the platform activates the card anyway (macOS), it hands activation straight back.
    pump(qapp, owner, lambda: QApplication.focusWidget() is focus)
    pump(qapp, owner, lambda: card.tricks.count() > 0 and card.timer.isActive())
    assert card.tricks.count() <= 6  # the most frequent ones, as in the design
    # The kayaker above, the trick below; «+» adds a name to the list.
    assert card.layout().indexOf(card.people_box) < card.layout().indexOf(card.tricks_box)
    assert card.people.itemAt(card.people.count() - 1).widget().text() == "+"
    chip = card.tricks.itemAt(0).widget()
    trick = chip.text()
    assert chip.focusPolicy() == Qt.FocusPolicy.NoFocus
    chip.click()
    good = next(card.grades.itemAt(i).widget() for i in range(card.grades.count())
                if card.grades.itemAt(i).widget().text() == "Удачно")
    good.click()
    pump(qapp, owner, lambda: QApplication.focusWidget() is focus)
    window.note_panel.flush()
    pump(qapp, owner, lambda: (window.project["cuts"][0]["clip"].get("note") or {}).get("fields", {}).get("trick") == trick
         and window.project["cuts"][0]["clip"]["note"]["fields"]["rating"] == "good")
    monkeypatch.setattr(type(window.note_panel), "ask_name", lambda self, parent=None: "Тимоха")
    card.people.itemAt(card.people.count() - 1).widget().click()
    pump(qapp, owner, lambda: any(card.people.itemAt(i).widget().text() == "Тимоха" and card.people.itemAt(i).widget().isChecked()
                                  for i in range(card.people.count())))
    window.note_panel.flush()
    pump(qapp, owner, lambda: window.project["cuts"][0]["clip"]["note"]["fields"].get("athlete") == "Тимоха")
    monkeypatch.setattr(type(card), "hovered", lambda self: True)
    card.expire()
    assert card.isVisible()  # the mouse is over it
    monkeypatch.undo()
    monkeypatch.setattr(type(card), "hovered", lambda self: False)
    card.expire()
    assert not card.isVisible()
    window.show_clip_card(window.project["cuts"][0])
    card.whole.click()  # «Вся заметка» opens the side panel
    pump(qapp, owner, lambda: window.note_panel.isVisible() and window.note_panel.note is not None)
    assert not card.isVisible() and window.note_panel.trick.text() == trick


@pytest.mark.qt
def test_leaving_fullscreen_hides_the_overlays(qapp, camera_window, authored_media, tmp_path):
    owner, window, players = fullscreen(qapp, camera_window, authored_media, tmp_path)
    move_mouse(window)
    window.create_cut([1, 4], [3, 4])
    pump(qapp, owner, lambda: window.cuts.count() == 1 and not window.pending)
    assert window.fullscreen_bar.isVisible() and window.clip_card.isVisible()
    window.toggle_fullscreen()
    pump(qapp, owner, lambda: not window.isFullScreen())
    window.update_overlays()
    assert not window.fullscreen_bar.isVisible() and not window.clip_card.isVisible()
    assert window.view_bar.isVisible() and window.transport.isVisible()


@pytest.mark.qt
def test_chrome_follows_a_fullscreen_change_reported_too_early(qapp, camera_window, authored_media, tmp_path, monkeypatch):
    """macOS animates fullscreen: the state-change event can come before the window is really fullscreen."""
    owner, window, players = camera_window
    window.auto_voice.setChecked(False)
    window.save_project(real_project(authored_media, tmp_path))
    pump(qapp, owner, lambda: window.project is not None and not window.pending)
    applied = window.window_state_changed
    monkeypatch.setattr(window, "window_state_changed", lambda: None)  # the event came while still windowed
    owner.showFullScreen()
    pump(qapp, owner, lambda: window.isFullScreen())
    assert window.view_bar.isVisible()
    monkeypatch.setattr(window, "window_state_changed", applied)
    pump(qapp, owner, lambda: not window.view_bar.isVisible())  # the next tick applies the real state
