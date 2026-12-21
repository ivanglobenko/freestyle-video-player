"""Stage 2 layout: which buttons show in one- and two-camera mode, and that at
1280×650 and up nothing in the review window overlaps or is cut off."""
import os

import pytest
from PySide6.QtCore import QRect, QSize

from test_clip_ui import pump
from test_multicam import real_project
from test_multicam_ui import camera_window, settle  # noqa: F401  (fixture)
from freestyle_video_player.ui.review_widgets import ActionButton

SHOTS = os.environ.get("REVIEW_SHOTS")


def two_cameras(qapp, fixture, authored_media, tmp_path):
    owner, window, players = fixture
    window.auto_voice.setChecked(False)
    window.save_project(real_project(authored_media, tmp_path))
    pump(qapp, owner, lambda: window.project is not None and not window.pending and not window.analysis.busy)
    settle(window.controller, players[1:])
    return owner, window, players


def rect_in(widget, ancestor):
    return QRect(widget.mapTo(ancestor, widget.rect().topLeft()), widget.size())


def visible_controls(window):
    rows = (window.header_row, window.clip_controls)
    result = []
    for row in rows:
        for index in range(row.row.count()):
            widget = row.row.itemAt(index).widget()
            if widget is not None and widget.isVisible():
                result.append(widget)
    result += [button for button in window.transport_buttons.values()]
    result += [window.time, window.slider, window.speed, window.fullscreen_button, window.cuts, window.stage]
    return result


def describe_row(row, widget):
    """What the layout and the widgets think, for a failure on another platform."""
    lines = [f"{widget.text()}: row {row.width()} needed {row.needed(False, [b for b in row.buttons() if b.compact])} "
             f"fitted {getattr(row, '_fitted', None) == row.signature()}"]
    for index in range(row.row.count()):
        item = row.row.itemAt(index)
        child = item.widget()
        lines.append(f"  {type(child).__name__ if child else 'spacer'} {getattr(child, 'text', lambda: '')()!r} "
                     f"hidden={child.isHidden() if child else None} geometry={item.geometry().width()} "
                     f"item_hint={item.sizeHint().width()} hint={child.sizeHint().width() if child else None} "
                     f"compact={getattr(child, 'compact', None)} style={getattr(child, 'toolButtonStyle', lambda: None)()}")
    return "\n".join(lines)


def assert_no_overlap(window):
    controls = visible_controls(window)
    area = window.rect()
    for widget in controls:
        rect = rect_in(widget, window)
        assert area.contains(rect), (widget, rect, area)
        assert rect.width() >= widget.minimumSizeHint().width() or rect.width() >= 24, (widget, rect)
    for row in (window.header_row, window.clip_controls):
        shown = [w for w in controls if w.parentWidget() is row]
        for left, right in zip(shown, shown[1:]):
            assert rect_in(left, window).right() < rect_in(right, window).left(), (left.text(), right.text())
        for widget in shown:
            if isinstance(widget, ActionButton) and not widget.compact:
                assert widget.width() >= widget.sizeHint().width(), describe_row(row, widget)
    assert window.stage.height() > 150


def shot(window, name):
    if SHOTS:
        window.owner.grab().save(os.path.join(SHOTS, name))


@pytest.mark.qt
def test_one_camera_shows_files_and_views_only(qapp, camera_window, authored_media, tmp_path):
    owner, window, players = camera_window
    assert window.files_button.isVisible() and window.one_view.isVisible() and window.two_views.isVisible()
    assert not window.align_button.isVisible() and not window.remove_camera_button.isVisible()
    assert not window.relink_button.isVisible() and not window.retry_save.isVisible()
    # No FREESTYLE title, no big «Открыть видео…» and no list of sessions in the window.
    assert not owner.header_widget.isVisible()
    assert not window.sessions.isVisible() and not window.activity_mode.isVisible() and not window.microphone.isVisible()
    titles = [action.text() for action in owner.file_menu.actions()]
    assert "Недавние записи" in titles
    autoskip = {action.text(): action for action in owner.autoskip_menu.actions()}
    autoskip["К следующему каякеру"].trigger()
    assert window.activity_mode.currentData() == "skip"
    assert "Ускорять один ракурс" in [action.text() for action in owner.settings_menu.actions()]
    assert "Микрофон" in [action.text() for action in owner.notes_menu.actions()]
    window.retro_menu.aboutToShow.emit()
    thirty = next(action for action in window.retro_menu.actions() if action.text().startswith("30 с"))
    thirty.trigger()
    assert window.retro.value() == 30 and window.retro_button.text() == "Последние 30 с"


@pytest.mark.qt
@pytest.mark.parametrize("size", [(1280, 650), (1440, 810), (1920, 1080)])
def test_two_camera_window_has_no_overlap(qapp, camera_window, authored_media, tmp_path, size):
    owner, window, players = two_cameras(qapp, camera_window, authored_media, tmp_path)
    assert window.align_button.isVisible() and window.remove_camera_button.isVisible()
    for begin, end in (([1, 4], [3, 4]), ([1, 1], [3, 2])):
        window.create_cut(begin, end)
        pump(qapp, owner, lambda: not window.pending)
    owner.resize(*size)
    pump(qapp, owner, lambda: owner.width() == size[0])
    for _ in range(5):  # let deferred re-layouts (key chips, retro text) settle, as on slower runners
        owner._tick()
        window.tick()
        qapp.processEvents()
    assert_no_overlap(window)
    assert len(window.slider.markers) == 2
    shot(window, f"layout-{size[0]}x{size[1]}.png")


@pytest.mark.qt
def test_narrow_window_turns_buttons_into_icons_and_recording_swaps_dictation(qapp, camera_window, authored_media, tmp_path):
    owner, window, players = two_cameras(qapp, camera_window, authored_media, tmp_path)
    owner.resize(1280, 650)
    pump(qapp, owner, lambda: owner.width() == 1280)
    window.resize(700, window.height())  # far below the supported size: icons with tooltips
    window.clip_controls.fit()
    compact = [button for button in window.clip_controls.buttons() if button.compact]
    assert compact and all(button.toolTip() for button in compact)
    owner.resize(1920, 1080)
    pump(qapp, owner, lambda: owner.width() == 1920)
    # The row re-fits on resize and on layout requests; give a slower platform its event passes.
    # Fonts are larger on Windows: there one button may stay an icon even at 1920 px.
    row = window.clip_controls
    pump(qapp, owner, lambda: sum(button.compact for button in row.buttons()) < len(compact), timeout=5)
    for _ in range(5):
        window.tick()
        qapp.processEvents()
    widened = [button for button in row.buttons() if button.compact]
    row.fit()
    assert widened == [button for button in row.buttons() if button.compact], describe_row(row, row.buttons()[0])
    for button in row.buttons():
        if button.isVisible() and not button.compact:
            assert button.width() >= button.sizeHint().width(), describe_row(row, button)
    owner.voice.state = "preparing"  # busy: a voice note is being recorded
    window.tick()
    assert window.action_buttons["voice_stop"].isVisible() and not window.action_buttons["record"].isVisible()
    owner.voice.state = "idle"
    window.tick()
    assert window.action_buttons["record"].isVisible() and not window.action_buttons["voice_stop"].isVisible()


@pytest.mark.qt
def test_export_progress_is_one_line_in_the_status_bar(qapp, camera_window, authored_media, tmp_path):
    owner, window, players = two_cameras(qapp, camera_window, authored_media, tmp_path)
    owner.resize(1280, 650)
    pump(qapp, owner, lambda: owner.width() == 1280)
    from test_export_feedback import Clips, Worker
    from freestyle_video_player.application.processing import ProcessingCoordinator
    coordinator = ProcessingCoordinator(Clips(tmp_path))
    coordinator.worker = Worker()
    coordinator.export(["clip-a", "clip-b"], tmp_path)
    window.export_panel.apply(coordinator.export_progress.snapshot())
    qapp.processEvents()
    assert window.export_panel.isVisible() and window.export_panel.cancel.isVisible()
    assert window.export_panel.parentWidget() is not window and window.export_panel.height() <= 30
    assert_no_overlap(window)
    shot(window, "layout-export.png")


@pytest.mark.qt
def test_timeline_mark_click_selects_fragment(qapp, camera_window, authored_media, tmp_path):
    owner, window, players = two_cameras(qapp, camera_window, authored_media, tmp_path)
    for begin, end in (([1, 4], [3, 4]), ([1, 1], [3, 2])):
        window.create_cut(begin, end)
        pump(qapp, owner, lambda: not window.pending)
    window.cuts.clearSelection()
    target = window.project["cuts"][1]["id"]
    window.slider.marker_clicked.emit(target)
    assert [window.cut_of(item)["id"] for item in window.cuts.selectedItems()] == [target]
    assert [marker[3] for marker in window.slider.markers if marker[2] == target] == [True]


@pytest.mark.qt
def test_fragment_cards_narrow_to_fit_the_strip(qapp, camera_window, authored_media, tmp_path):
    """As in the design, seven cards fit the strip at 1440 px, also with the note panel open."""
    from freestyle_video_player.ui.review_widgets import CARD_MIN_WIDTH, CARD_SIZE
    owner, window, players = camera_window
    owner.resize(1440, 810)
    window.auto_voice.setChecked(False)
    window.save_project(real_project(authored_media, tmp_path))
    pump(qapp, owner, lambda: window.project is not None and not window.pending)
    for index in range(7):
        pump(qapp, owner, window.can_mark)
        window.create_cut([1 + index * 3, 20], [2 + index * 3, 20])
        pump(qapp, owner, lambda: not window.pending)
    pump(qapp, owner, lambda: window.cuts.count() == 7)
    qapp.processEvents()
    wide = window.cuts.visualItemRect(window.cuts.item(0)).width()
    assert CARD_MIN_WIDTH <= wide <= CARD_SIZE.width()
    assert window.cuts.horizontalScrollBar().maximum() == 0
    window.focus_cut(0)
    window.toggle_note_panel()
    pump(qapp, owner, lambda: window.note_panel.isVisible())
    for _ in range(5):
        qapp.processEvents()
    assert window.cuts.visualItemRect(window.cuts.item(0)).width() < wide
    assert window.cuts.horizontalScrollBar().maximum() == 0


@pytest.mark.qt
def test_button_row_does_not_refit_while_nothing_changes(qapp, camera_window, authored_media, tmp_path):
    """Measuring a button requests a layout; that must not make the row re-fit on every event pass."""
    owner, window, players = two_cameras(qapp, camera_window, authored_media, tmp_path)
    owner.resize(1280, 650)
    for _ in range(20):
        qapp.processEvents()
    row, calls = window.clip_controls, []
    original = row.fit
    row.fit = lambda: (calls.append(1), original())
    for _ in range(30):
        qapp.processEvents()
    assert len(calls) <= 1
    window.retro_button.setText("Последние 30 с")  # a real change still re-fits
    for _ in range(5):
        qapp.processEvents()
    assert calls
    calls.clear()
    window.retro_button.set_extra_style("QToolButton { padding-left: 60px; }")  # wider, same text (font, style)
    for _ in range(5):
        qapp.processEvents()
    assert calls
    assert window.retro_button.compact or window.retro_button.width() >= window.retro_button.sizeHint().width()


@pytest.mark.qt
def test_button_row_follows_a_size_change_without_a_layout_request(qapp, camera_window, authored_media, tmp_path, monkeypatch):
    """On Windows a button grew without asking for a layout and stayed squeezed at 1920 px."""
    owner, window, players = two_cameras(qapp, camera_window, authored_media, tmp_path)
    owner.resize(1920, 1080)
    pump(qapp, owner, lambda: owner.width() == 1920)
    for _ in range(5):
        qapp.processEvents()
    button = window.retro_button
    grown = button.sizeHint().width() + 40
    original = ActionButton.sizeHint
    # No updateGeometry(), as a style could do; Qt's layout calls the class's method.
    monkeypatch.setattr(ActionButton, "sizeHint",
                        lambda self: QSize(grown, self.height()) if self is button else original(self))
    for _ in range(3):
        window.tick()
        qapp.processEvents()
    assert button.width() >= grown, describe_row(window.clip_controls, button)


@pytest.mark.qt
def test_autoskip_says_whether_it_runs(qapp, camera_window, authored_media, tmp_path):
    """Autoskip is chosen in the menu: the status bar must show that it is on, or why it cannot work."""
    owner, window, players = two_cameras(qapp, camera_window, authored_media, tmp_path)
    window.analysis.runs = [[None] * len(runs) for runs in window.analysis.runs]  # nothing analysed yet
    assert not window.autoskip_badge.isVisible()
    autoskip = {action.text(): action for action in owner.autoskip_menu.actions()}
    autoskip["К следующему каякеру"].trigger()
    message = owner.statusBar().currentMessage()
    assert "нет результатов анализа" in message and "Область и анализ" in message, message
    window.tick()
    assert window.autoskip_badge.isVisible() and window.autoskip_badge.text().startswith("Автопропуск:")
    assert window.autoskip_badge.property("state") == "problem", window.autoskip_badge.text()
    autoskip["Обычный просмотр"].trigger()
    window.tick()
    assert not window.autoskip_badge.isVisible() and owner.statusBar().currentMessage() == "Автопропуск выключен"
    autoskip["Пустые участки: 8×"].trigger()
    window.tick()
    assert window.autoskip_badge.isVisible()
    window.autoskip_badge.off.click()  # its own button turns it off
    window.tick()
    assert not window.autoskip_badge.isVisible() and window.activity_mode.currentData() == "normal"


@pytest.mark.qt
def test_export_menu_exports_all_fragments(qapp, camera_window, authored_media, tmp_path, monkeypatch):
    owner, window, players = two_cameras(qapp, camera_window, authored_media, tmp_path)
    calls = []
    monkeypatch.setattr(window, "export", lambda all_cuts=False: calls.append(all_cuts))
    actions = {action.text(): action for action in owner.export_menu.actions()}
    actions["Экспортировать все фрагменты"].trigger()
    assert calls == [True]


@pytest.mark.qt
def test_paused_frame_is_drawn_again_after_a_fullscreen_change(qapp, camera_window, authored_media, tmp_path, monkeypatch):
    """A native view resized while paused could keep a black picture on macOS."""
    import time
    owner, window, players = two_cameras(qapp, camera_window, authored_media, tmp_path)
    import sys
    monkeypatch.setattr(sys, "platform", "darwin")
    calls = []
    monkeypatch.setattr(window.controller, "seek", lambda at: calls.append(at))
    assert not window.controller.playing
    window.window_state_changed()
    deadline = time.monotonic() + 2
    while not calls and time.monotonic() < deadline:
        qapp.processEvents()
    assert calls == [pytest.approx(window.controller.position, abs=.05)]
    calls.clear()
    window.window_state_changed()
    window.mark_transport()  # the user seeks or plays meanwhile: no extra seek
    deadline = time.monotonic() + 2.2
    while time.monotonic() < deadline:
        qapp.processEvents()
    assert calls == []
    owner._settle_fullscreen("done")  # the animation ended: the final size gets a fresh frame
    deadline = time.monotonic() + 2
    while not calls and time.monotonic() < deadline:
        qapp.processEvents()
    assert calls and window.paused_redraws >= 2


@pytest.mark.qt
def test_camera_analysis_progress_is_shown_beside_export(qapp, camera_window, authored_media, tmp_path, monkeypatch):
    owner, window, players = two_cameras(qapp, camera_window, authored_media, tmp_path)
    panel, analysis = window.analysis_panel, window.analysis
    window.update_analysis_panel()
    assert not panel.isVisible()  # loading saved results is not a run
    parts = window.project["tracks"][0]["parts"]
    analysis.active = {"op": "analyze", "camera": 0, "id": "x"}
    analysis.runs[0] = [{"start": 0., "covered_until": 1., "state": "running"}] + [None] * (len(parts) - 1)
    window.update_analysis_panel()
    assert panel.isVisible() and panel.progress.isVisible() and 0 < panel.progress.value() < 1000
    assert panel.title.text() == "Анализ камеры 1" and "частей 0/" in panel.status.text(), panel.text()
    analysis.active = None
    window.update_analysis_panel()
    assert panel.title.text() == "✓ Анализ завершён" and not panel.progress.isVisible()
    panel.button.click()
    assert not panel.isVisible()
    analysis.active = {"op": "analyze", "camera": 0, "id": "y"}
    window.update_analysis_panel()
    cancelled = []
    monkeypatch.setattr(analysis, "cancel", lambda: cancelled.append(True))
    panel.button.click()
    analysis.active = None
    window.update_analysis_panel()
    assert cancelled and panel.title.text() == "Анализ отменён"
    window._analysis_shown = 'busy'
    window._analysis_cancelled = False
    analysis.message = "Модель не найдена"
    window.update_analysis_panel()
    assert panel.property("state") == "problem" and panel.status.text() == "Модель не найдена"
