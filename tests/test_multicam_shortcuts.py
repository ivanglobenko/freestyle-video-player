import pytest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from test_clip_ui import pump
from test_multicam import real_project
from test_multicam_ui import camera_window, settle


def ready(qapp, camera_window, authored_media, tmp_path):
    owner, window, players = camera_window
    window.save_project(real_project(authored_media, tmp_path))
    pump(qapp, owner, lambda: window.project is not None and not window.pending and not window.analysis.busy)
    settle(window.controller, players[1:])
    window.timer.stop()
    window.activateWindow()
    qapp.processEvents()
    return owner, window, players


@pytest.mark.qt
@pytest.mark.parametrize('control', ['sessions', 'primary', 'activity_mode', 'microphone', 'slider', 'cuts'])
def test_transport_keys_work_with_camera_controls_focused(qapp, camera_window, authored_media, tmp_path, control):
    owner, window, players = ready(qapp, camera_window, authored_media, tmp_path)
    widget = getattr(window, control)
    widget.setFocus()
    qapp.processEvents()
    QTest.keyClick(widget, Qt.Key.Key_Space)
    assert window.controller.playing
    assert not owner.controller.state.desired_playing
    QTest.keyClick(widget, Qt.Key.Key_Space)
    assert not window.controller.playing
    QTest.keyClick(widget, Qt.Key.Key_Right)
    assert window.controller.position == pytest.approx(3., abs=.01)
    settle(window.controller, players[1:])
    QTest.keyClick(widget, Qt.Key.Key_Left)
    assert window.controller.position == pytest.approx(0., abs=.01)


@pytest.mark.qt
def test_fullscreen_hotkey_from_speed_control_then_video_keys(qapp, camera_window, authored_media, tmp_path):
    owner, window, players = ready(qapp, camera_window, authored_media, tmp_path)
    window.speed.setFocus()
    QTest.keyClick(window.speed, Qt.Key.Key_F11)
    qapp.processEvents()
    assert window.isFullScreen()
    video = window.stage.cards[0].surface
    QTest.keyClick(video, Qt.Key.Key_Space)
    assert window.controller.playing
    QTest.keyClick(video, Qt.Key.Key_Escape)
    qapp.processEvents()
    assert not window.isFullScreen()


@pytest.mark.qt
def test_marks_work_after_camera_selection(qapp, camera_window, authored_media, tmp_path):
    owner, window, players = ready(qapp, camera_window, authored_media, tmp_path)
    window.primary.setFocus()
    window.seek(.25)
    settle(window.controller, players[1:])
    QTest.keyClick(window.primary, Qt.Key.Key_I)
    assert window.draft == [1, 4]
    pump(qapp, owner, lambda: not window.pending)
    window.seek(.75)
    settle(window.controller, players[1:])
    QTest.keyClick(window.primary, Qt.Key.Key_O)
    pump(qapp, owner, lambda: window.cuts.count() == 1 and not window.pending)
    assert len(window.project['cuts'][0]['spans']) == 2
    window.primary.setFocus()
    QTest.keyClick(window.primary, Qt.Key.Key_K)
    assert window.draft is not None
    pump(qapp, owner, lambda: not window.pending)
    QTest.keyClick(window.primary, Qt.Key.Key_K, Qt.KeyboardModifier.ShiftModifier)
    assert window.draft is None


@pytest.mark.qt
def test_duration_presets_and_secondary_toggle_have_distinct_configurable_keys(qapp, camera_window, authored_media, tmp_path):
    from freestyle_video_player.application.settings import DEFAULT_SHORTCUTS
    from freestyle_video_player.ui.window import normalize_shortcuts
    owner, window, players = ready(qapp, camera_window, authored_media, tmp_path)
    assert normalize_shortcuts({k: v for k, v in DEFAULT_SHORTCUTS.items() if k != 'toggle_secondary'})['toggle_secondary'] == 'Ctrl+Shift+2'
    window.primary.setFocus()
    for key, duration in ((Qt.Key.Key_1, 10), (Qt.Key.Key_2, 20), (Qt.Key.Key_3, 30)):
        QTest.keyClick(window.primary, key, Qt.KeyboardModifier.ControlModifier)
        assert window.retro.value() == duration
        assert window.secondary.isChecked()
        assert window.cuts.count() == 0
    QTest.keyClick(window.primary, Qt.Key.Key_2, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
    assert not window.secondary.isChecked()
    owner.apply_clip_shortcuts(dict(owner.bindings, play_pause='P', toggle_secondary='Ctrl+H'))
    video = window.stage.cards[0].surface
    video.setFocus()
    QTest.keyClick(video, Qt.Key.Key_Space)
    assert not window.controller.playing
    QTest.keyClick(video, Qt.Key.Key_P)
    assert window.controller.playing
    QTest.keyClick(video, Qt.Key.Key_H, Qt.KeyboardModifier.ControlModifier)
    assert window.secondary.isChecked()


@pytest.mark.qt
def test_legacy_custom_key_is_preserved_when_new_secondary_default_is_occupied(qapp, camera_window, authored_media, tmp_path):
    import json
    from freestyle_video_player.application.settings import DEFAULT_SHORTCUTS, SettingsStore
    from freestyle_video_player.ui.window import normalize_shortcuts
    owner, window, players = ready(qapp, camera_window, authored_media, tmp_path)
    saved = {k: v for k, v in DEFAULT_SHORTCUTS.items() if k != 'toggle_secondary'}
    saved['play_pause'] = 'Ctrl+Shift+2'
    assert normalize_shortcuts(saved)['toggle_secondary'] == ''
    owner.apply_clip_shortcuts(saved, replace=True)
    assert owner.bindings['play_pause'] == window.bindings['play_pause'] == 'Ctrl+Shift+2'
    assert window.bindings['toggle_secondary'] == ''
    QTest.keyClick(window.primary, Qt.Key.Key_2, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
    assert window.controller.playing and window.secondary.isChecked()
    store = SettingsStore(tmp_path / 'legacy-json')
    store.path.parent.mkdir()
    store.path.write_text(json.dumps({'schema_version': 1, 'shortcuts': saved}), encoding='utf-8')
    assert store.load()['play_pause'] == 'Ctrl+Shift+2'
    assert store.load()['toggle_secondary'] == ''


@pytest.mark.qt
@pytest.mark.parametrize('kind', ['line', 'text', 'plain', 'editable_combo', 'spinbox'])
def test_shortcuts_preserve_real_editor_input_and_function_keys(qapp, camera_window, authored_media, tmp_path, kind):
    from PySide6 import QtWidgets as W
    owner, window, players = ready(qapp, camera_window, authored_media, tmp_path)
    editor = {'line': W.QLineEdit, 'text': W.QTextEdit, 'plain': W.QPlainTextEdit,
              'editable_combo': W.QComboBox, 'spinbox': W.QDoubleSpinBox}[kind](window)
    if kind == 'editable_combo':
        editor.setEditable(True)
    if kind == 'spinbox':
        editor.setRange(0, 1000)
    editor.show()
    editor.setFocus()
    qapp.processEvents()
    target = editor.lineEdit() if kind in ('editable_combo', 'spinbox') else editor
    if kind == 'spinbox':
        target.selectAll()
        QTest.keyClicks(target, '123')
        assert '123' in target.text()
    else:
        QTest.keyClicks(target, 'I O K R V, pan am')
        actual = editor.toPlainText() if kind in ('text', 'plain') else editor.currentText() if kind == 'editable_combo' else editor.text()
        assert actual == 'I O K R V, pan am'
    assert not window.controller.playing and window.draft is None
    QTest.keyClick(target, Qt.Key.Key_F11)
    qapp.processEvents()
    assert window.isFullScreen()
    assert not owner.isFullScreen()
    editor.close()
