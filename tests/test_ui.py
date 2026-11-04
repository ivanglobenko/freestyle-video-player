import pytest

from freestyle_video_player.application.player import PlayerEvent


@pytest.mark.qt
def test_window_controls_loading_stale_file_and_shortcuts(qapp, fake_player, tmp_path):
    from freestyle_video_player.ui.window import PlayerWindow, normalize_shortcuts
    from freestyle_video_player.application.settings import DEFAULT_SHORTCUTS

    window = PlayerWindow(tmp_path, backend_factory=lambda *args, **kwargs: fake_player, enable_clips=False)
    window.show()
    window.open_media("sample.ts")
    assert not window.buttons["play_pause"].isEnabled()
    fake_player.ready()
    window._tick()
    assert window.buttons["play_pause"].isEnabled()
    assert window.file_label.text() == "sample.ts"
    window.run_action("play_pause")
    assert window.buttons["play_pause"].text() == "Пауза"
    window.run_action("back")
    assert fake_player.calls[-1][2][0] == "seek"
    with pytest.raises(ValueError, match="уже назначено"):
        normalize_shortcuts(dict(DEFAULT_SHORTCUTS, back="Space"))
    assert normalize_shortcuts(DEFAULT_SHORTCUTS) == DEFAULT_SHORTCUTS
    window.close()
    assert fake_player.closed
    qapp.processEvents()


@pytest.mark.qt
def test_typing_in_an_editor_does_not_toggle_playback(qapp, fake_player, tmp_path):
    from PySide6.QtWidgets import QLineEdit
    from PySide6.QtTest import QTest
    from freestyle_video_player.ui.window import PlayerWindow

    window = PlayerWindow(tmp_path, backend_factory=lambda *args, **kwargs: fake_player, enable_clips=False)
    editor = QLineEdit(window)
    window.show()
    window.open_media("sample.mp4")
    fake_player.ready()
    window._tick()
    editor.show()
    editor.setFocus()
    qapp.processEvents()
    count = len(fake_player.calls)
    window.run_action("play_pause", from_shortcut=True)
    assert len(fake_player.calls) == count
    QTest.keyClicks(editor, "Ivan, pan am")
    assert editor.text() == "Ivan, pan am"
    assert len(fake_player.calls) == count
    window.close()
    qapp.processEvents()


@pytest.mark.qt
def test_probe_requires_progress_from_nonzero_initial_video_position(qapp, fake_player, tmp_path):
    from freestyle_video_player.ui.probe import PlayerProbe
    from freestyle_video_player.ui.window import PlayerWindow

    window = PlayerWindow(tmp_path, backend_factory=lambda *args, **kwargs: fake_player, enable_clips=False)
    window.open_media("sample.ts")
    fake_player.ready()
    window._tick()
    state = window.controller.state
    state.position, state.properties["pause"] = 0.7, True
    probe = PlayerProbe(window, ["sample.ts"], lambda *args: None)
    probe.timer.stop()
    probe.next_file()
    _, play, completed = probe.steps[1]
    play()
    assert not completed()
    state.properties["pause"] = False
    assert not completed()
    state.position = 0.91
    assert completed()
    window.close()
    qapp.processEvents()
