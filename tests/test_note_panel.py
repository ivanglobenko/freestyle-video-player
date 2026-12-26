"""Stage 3: the note panel beside the video replaces the note dialog."""
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from note_panel_helpers import open_panel, save_panel
from test_clip_ui import pump
from test_multicam import real_project
from test_multicam_ui import camera_window, settle  # noqa: F401  (fixture)
from freestyle_video_player.ui.review_widgets import CARD_ROLE


def with_cuts(qapp, fixture, authored_media, tmp_path, count=3):
    owner, window, players = fixture
    window.auto_voice.setChecked(False)
    window.save_project(real_project(authored_media, tmp_path))
    pump(qapp, owner, lambda: window.project is not None and not window.pending and not window.analysis.busy)
    settle(window.controller, players[1:])
    for index in range(count):
        window.create_cut([4 + index * 4, 20], [6 + index * 4, 20])
        pump(qapp, owner, lambda: not window.pending)
    pump(qapp, owner, lambda: window.cuts.count() == count)
    owner.resize(1440, 810)
    return owner, window, players


def card_cut(window, row):
    """The fragment shown on card ``row`` (cards are in recording order)."""
    cut_id = window.cut_of(window.cuts.item(row))["id"]
    return next(cut for cut in window.project["cuts"] if cut["id"] == cut_id)


def note_of(window, row):
    return card_cut(window, row)["clip"].get("note") or {}


def service(owner):
    return owner.clip_feature.repository


@pytest.mark.qt
def test_panel_shrinks_the_video_and_autosaves_after_a_pause(qapp, camera_window, authored_media, tmp_path):
    owner, window, players = with_cuts(qapp, camera_window, authored_media, tmp_path)
    qapp.processEvents()
    width = window.stage.width()
    panel = open_panel(qapp, owner, window, 0)
    qapp.processEvents()
    assert window.stage.width() < width and window.stage.geometry().right() < panel.geometry().left() + 2
    assert panel.title.text() == "Фрагмент 1 из 3" and owner._note_dialog is None
    # Not recording: only «Надиктовать», no stop/cancel buttons.
    assert panel.record.isVisible() and not panel.voice_stop.isVisible() and not panel.voice_cancel.isVisible()
    panel.trick.setText("Loop")
    assert panel.dirty and panel.timer.isActive() and panel.save_request is None
    pump(qapp, owner, lambda: note_of(window, 0).get("fields", {}).get("trick") == "Loop", timeout=5)
    assert not panel.dirty and panel.status.text() == "Сохранено"


@pytest.mark.qt
def test_changing_fragment_and_closing_save_and_required_fields_do_not_block(qapp, camera_window, authored_media, tmp_path):
    owner, window, players = with_cuts(qapp, camera_window, authored_media, tmp_path)
    service(owner).executor.submit(lambda: service(owner).library.save_note_settings(
        {"require_trick": True, "require_description": False})).result(5)
    owner.voice.note_settings = dict(owner.voice.note_settings, require_trick=True)
    panel = open_panel(qapp, owner, window, 0)
    panel.athlete.setText("Анна")  # no trick: the fragment stays unfilled but the name is kept
    assert panel.unfilled.isVisible()
    QTest.keyClick(panel.athlete, Qt.Key.Key_Return)  # Enter: save and go to the next fragment
    pump(qapp, owner, lambda: panel.note is not None and panel.note["clip_id"] == card_cut(window, 1)["clip"]["id"])
    pump(qapp, owner, lambda: note_of(window, 0).get("fields", {}).get("athlete") == "Анна")
    assert window.cuts.item(0).data(CARD_ROLE)[3]  # «Заполнить»
    assert panel.title.text() == "Фрагмент 2 из 3" and window.cuts.currentRow() == 1
    panel.trick.setText("Spin")
    panel.close_panel()  # closing saves without waiting for the pause
    assert not panel.isVisible()
    pump(qapp, owner, lambda: note_of(window, 1).get("fields", {}).get("trick") == "Spin")
    assert not window.cuts.item(1).data(CARD_ROLE)[3]
    assert [marker[1] for marker in window.slider.markers] == [False, True, False]


@pytest.mark.qt
def test_description_takes_newlines_and_ctrl_enter_moves_on(qapp, camera_window, authored_media, tmp_path):
    owner, window, players = with_cuts(qapp, camera_window, authored_media, tmp_path)
    panel = open_panel(qapp, owner, window, 0)
    panel.description.setFocus()
    QTest.keyClicks(panel.description, "first")
    QTest.keyClick(panel.description, Qt.Key.Key_Return)
    QTest.keyClicks(panel.description, "second")
    assert panel.description.toPlainText() == "first\nsecond" and window.cuts.currentRow() == 0
    QTest.keyClick(panel.description, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    pump(qapp, owner, lambda: window.cuts.currentRow() == 1 and panel.note is not None
         and panel.note["clip_id"] == card_cut(window, 1)["clip"]["id"])
    pump(qapp, owner, lambda: note_of(window, 0).get("fields", {}).get("description") == "first\nsecond")
    panel.previous.click()
    pump(qapp, owner, lambda: window.cuts.currentRow() == 0 and panel.description.toPlainText() == "first\nsecond")


@pytest.mark.qt
def test_keys_stay_in_fields_and_esc_closes_panel_before_fullscreen(qapp, camera_window, authored_media, tmp_path):
    owner, window, players = with_cuts(qapp, camera_window, authored_media, tmp_path)
    window.cuts.setCurrentRow(0)
    window.toggle_fullscreen()
    qapp.processEvents()
    QTest.keyClick(window.stage.cards[0].surface, Qt.Key.Key_E)  # E opens the panel
    panel = window.note_panel
    pump(qapp, owner, lambda: panel.isVisible() and panel.note is not None)
    begin = list(card_cut(window, 0)["begin"])
    panel.athlete.setFocus()
    QTest.keyClicks(panel.athlete, "Eli io")  # E, I, O and Space are letters here
    assert panel.athlete.text() == "Eli io" and panel.isVisible()
    assert not window.controller.playing and card_cut(window, 0)["begin"] == begin and window.draft is None
    QTest.keyClick(panel.athlete, Qt.Key.Key_Escape)
    assert not panel.isVisible() and window.isFullScreen()
    pump(qapp, owner, lambda: note_of(window, 0).get("fields", {}).get("athlete") == "Eli io")
    QTest.keyClick(window.stage.cards[0].surface, Qt.Key.Key_Escape)
    qapp.processEvents()
    assert not window.isFullScreen()


@pytest.mark.qt
def test_late_transcription_does_not_overwrite_a_manual_edit(qapp, camera_window, authored_media, tmp_path):
    owner, window, players = with_cuts(qapp, camera_window, authored_media, tmp_path)
    panel = open_panel(qapp, owner, window, 0)
    note = dict(panel.note)
    panel.trick.setText("Blunt")  # typed by hand, not saved yet
    panel.timer.stop()
    # Meanwhile the library gets a newer revision (as a transcription would write it).
    library = service(owner).library
    service(owner).executor.submit(lambda: library.connection.execute(
        "UPDATE notes SET revision=revision+1, edited_text=?, fields_json=? WHERE id=?",
        ("Анна, луп, поздно", '{"athlete": "Анна", "trick": "Loop", "direction": "", "description": "поздно", "rating": ""}',
         note["id"]))).result(5)
    panel.flush()  # stale revision: refused, the typed trick stays
    pump(qapp, owner, lambda: panel.status.text().startswith("Не сохранено"))
    assert panel.trick.text() == "Blunt"
    # The newer note is read again and merged: untouched fields take it, the edit wins; then it is saved.
    pump(qapp, owner, lambda: not panel.dirty and panel.save_request is None, timeout=10)
    saved = service(owner).executor.submit(lambda: library.note(note["id"])).result(5)
    assert saved["fields"]["trick"] == "Blunt" and saved["fields"]["athlete"] == "Анна"
    assert saved["edited_text"] == "Анна, луп, поздно" and panel.text.toPlainText() == "Анна, луп, поздно"


@pytest.mark.qt
def test_failed_save_keeps_text_and_shows_the_refusal(qapp, camera_window, authored_media, tmp_path, monkeypatch):
    owner, window, players = with_cuts(qapp, camera_window, authored_media, tmp_path)
    panel = open_panel(qapp, owner, window, 0)
    monkeypatch.setattr(owner.voice, "save_note", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("диск занят")))
    panel.description.setPlainText("важный текст")
    panel.flush()
    assert panel.description.toPlainText() == "важный текст" and panel.dirty
    assert "диск занят" in panel.status.text()
    monkeypatch.undo()
    save_panel(qapp, owner, panel)
    assert note_of(window, 0)["fields"]["description"] == "важный текст"


@pytest.mark.qt
def test_i_and_o_move_the_selected_fragment_only_with_the_panel_open(qapp, camera_window, authored_media, tmp_path):
    owner, window, players = with_cuts(qapp, camera_window, authored_media, tmp_path, count=1)
    window.seek(.1)
    settle(window.controller, players[1:])
    pump(qapp, owner, window.can_mark)
    window.mark_in()
    assert window.draft is not None  # without the panel: an ordinary start mark
    window.cancel_mark()
    panel = open_panel(qapp, owner, window, 0)
    window.seek(.5)
    settle(window.controller, players[1:])
    pump(qapp, owner, window.can_mark)
    window.mark_out()
    pump(qapp, owner, lambda: panel.retime_request is None and not window.pending)
    assert window.project["cuts"][0]["end"] == [1, 2] and panel.end.text() == "00:00:00.500"
    assert window.draft is None and window.cuts.count() == 1


@pytest.mark.qt
def test_chips_come_from_saved_notes_and_dictionary(qapp, camera_window, authored_media, tmp_path):
    owner, window, players = with_cuts(qapp, camera_window, authored_media, tmp_path)
    from note_panel_helpers import fill_note
    fill_note(qapp, owner, window, 0, athlete="Макс", trick="Roundhouse")
    panel = window.note_panel
    panel.close_panel()
    panel = open_panel(qapp, owner, window, 1)
    pump(qapp, owner, lambda: panel.athlete_flow.count() > 0)
    athletes = [panel.athlete_flow.itemAt(i).widget().text() for i in range(panel.athlete_flow.count())]
    tricks = [panel.trick_flow.itemAt(i).widget().text() for i in range(panel.trick_flow.count())]
    assert athletes[0] == "Макс" and tricks[0] == "Roundhouse" and len(tricks) > 1
    assert "Пан Ам" in panel.completer.model().stringList()
    athletes = panel.athlete_completer.model().stringList()
    assert athletes[0] == "Макс" and "Маша" in athletes  # library athletes, then popular names
    next(panel.trick_flow.itemAt(i).widget() for i in range(panel.trick_flow.count())
         if panel.trick_flow.itemAt(i).widget().text() == "Roundhouse").click()
    assert panel.trick.text() == "Roundhouse" and panel.dirty
    # The fragment card: the kayaker above, the trick below.
    assert window.cuts.item(0).data(CARD_ROLE)[1:3] == ("Макс", "Roundhouse")


@pytest.mark.qt
def test_names_are_added_and_taken_out_from_the_chips_and_the_name_list(qapp, camera_window, authored_media, tmp_path,
                                                                        monkeypatch):
    owner, window, players = with_cuts(qapp, camera_window, authored_media, tmp_path, count=1)
    panel = open_panel(qapp, owner, window, 0)
    chips = lambda: [panel.athlete_flow.itemAt(i).widget().text() for i in range(panel.athlete_flow.count())]
    pump(qapp, owner, lambda: chips() == ["+"])
    monkeypatch.setattr(type(panel), "ask_name", lambda self, parent=None: "Тимоха")
    panel.athlete_flow.itemAt(0).widget().click()
    assert panel.athlete.text() == "Тимоха"
    pump(qapp, owner, lambda: chips() == ["Тимоха", "+"])
    assert panel.athlete_completer.model().stringList()[0] == "Тимоха"
    chip = panel.athlete_flow.itemAt(0).widget()
    assert chip.contextMenuPolicy() == Qt.ContextMenuPolicy.CustomContextMenu
    panel.remove_name("Тимоха")
    pump(qapp, owner, lambda: chips() == ["+"])
    # The name list: unticked names leave the suggestions and the speech hints.
    dialog = owner.edit_names(window)
    pump(qapp, owner, lambda: dialog.list.count() > 0)
    rows = {dialog.list.item(row).text(): dialog.list.item(row) for row in range(dialog.list.count())}
    assert rows["Тимоха"].checkState() == Qt.CheckState.Unchecked and rows["Маша"].checkState() == Qt.CheckState.Checked
    rows["Маша"].setCheckState(Qt.CheckState.Unchecked)
    dialog.new_name.setText("Пётр Петров")
    dialog.add()
    dialog.save()
    pump(qapp, owner, lambda: owner._names_dialog is None)
    pump(qapp, owner, lambda: chips() == ["Пётр Петров", "+"])
    names = panel.athlete_completer.model().stringList()
    assert "Маша" not in names and "Тимоха" not in names and "Саша" in names


def test_e_is_a_new_action_that_yields_to_a_saved_key(tmp_path):
    import json
    from freestyle_video_player.application.settings import SettingsStore
    store = SettingsStore(tmp_path)
    store.path.write_text(json.dumps({"schema_version": 1, "shortcuts": {"retro": "E"}}), encoding="utf-8")
    values = store.load()
    assert values["retro"] == "E" and values["note_panel"] == ""
    (tmp_path / "settings.json").write_text(json.dumps({"schema_version": 1, "shortcuts": {}}), encoding="utf-8")
    assert store.load()["note_panel"] == "E"


@pytest.mark.qt
def test_click_goes_to_the_note_and_double_click_opens_it(qapp, camera_window, authored_media, tmp_path, monkeypatch):
    owner, window, players = with_cuts(qapp, camera_window, authored_media, tmp_path, count=2)
    from freestyle_video_player.domain.multicam import seconds
    seeks = []
    monkeypatch.setattr(window, "seek", lambda at: seeks.append(at))
    item = window.cuts.item(1)
    rect = window.cuts.visualItemRect(item)
    QTest.mouseClick(window.cuts.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
    cut = window.cut_of(item)
    assert item.isSelected() and seeks == [seconds(cut["begin"])] and not window.note_panel.isVisible()
    QTest.mouseClick(window.cuts.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier,
                     window.cuts.visualItemRect(window.cuts.item(0)).center())
    assert len(seeks) == 1  # Ctrl only adds to the selection
    QTest.mouseClick(window.cuts.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
    QTest.mouseDClick(window.cuts.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())  # the second press
    pump(qapp, owner, lambda: window.note_panel.isVisible())
    assert window.note_panel.cut["id"] == cut["id"]
