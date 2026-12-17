import pytest

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QWidget

from test_clip_ui import pump
from test_multicam import real_project
from test_multicam_ui import camera_window, settle
from freestyle_video_player.application.player import PlayerEvent


def ready(qapp, fixture, authored_media, tmp_path):
    owner, window, players = fixture
    window.auto_voice.setChecked(False)
    window.save_project(real_project(authored_media, tmp_path))
    pump(qapp, owner, lambda: window.project is not None and not window.pending and not window.analysis.busy)
    settle(window.controller, players[1:])
    return owner, window, players


@pytest.mark.qt
def test_view_switch_is_hidden_in_fullscreen_and_keeps_paired_recording(qapp, camera_window, authored_media, tmp_path):
    # The top bar (files, views) is not shown in fullscreen any more; the view
    # still changes there with Ctrl+Shift+2 and fragments keep both cameras.
    owner, window, players = ready(qapp, camera_window, authored_media, tmp_path)
    window.toggle_fullscreen()
    qapp.processEvents()
    assert not window.view_bar.isVisible() and window.two_views.isChecked()
    window.one_view.click()
    settle(window.controller, players[1:])
    assert window.one_view.isChecked() and not window.two_views.isChecked()
    assert not window.stage.cards[1].isVisible()
    assert not window.view_bar.isVisible() and not window.transport.isVisible()
    pump(qapp, owner, lambda: not window.pending)
    window.create_cut([1, 4], [3, 4])
    pump(qapp, owner, lambda: window.cuts.count() == 1 and not window.pending)
    assert len(window.project['cuts'][0]['spans']) == 2
    window.two_views.click()
    settle(window.controller, players[1:])
    assert window.stage.cards[1].isVisible()


class Composite(QWidget):
    render_error = Signal(str)
    backend_options = {'software_rendering': True}
    def attach_player(self, player):
        self.player = player


@pytest.mark.qt
def test_single_output_switch_preserves_position_draft_and_play_intent(qapp, camera_window, authored_media, tmp_path, monkeypatch):
    from freestyle_video_player.ui import multicam_stage
    owner, window, players = ready(qapp, camera_window, authored_media, tmp_path)
    monkeypatch.setattr(multicam_stage, 'make_video_surface', lambda composite=False: Composite() if composite else QFrame())
    calls = []
    factory = owner._factory
    def create(*args, **kwargs):
        calls.append((args[0], kwargs))
        return factory(*args, **kwargs)
    owner._factory = create
    window.controller.clock = lambda: 10.
    window.seek(.5)
    settle(window.controller, players[1:])
    window.draft = [1, 4]
    window.controller.play()
    window.single_gpu.setChecked(True)
    window.sync_output_mode()
    assert not window._native_single  # Two visible cameras keep compatible output.
    window.one_view.click()
    window.sync_output_mode()
    assert window._native_single and window.controller.position == .5
    assert window.controller.playing and window.draft == [1, 4]
    assert all(port.closed for port in players[1:3])
    assert calls[-2][0] is not None and calls[-1][0] is None
    settle(window.controller, players[-2:])
    assert window.controller.controllers[0].state.desired_playing
    window.change_primary(1)
    window.sync_output_mode()
    settle(window.controller, players[-2:])
    assert calls[-2][0] is None and calls[-1][0] is not None
    assert window.controller.preview_cameras == (1,)
    assert window.controller.position == .5 and window.draft == [1, 4]
    window.two_views.click()
    window.sync_output_mode()
    assert not window._native_single
    assert all(wid is None and kwargs['software_rendering'] for wid, kwargs in calls[-2:])
    settle(window.controller, players[-2:])
    assert window.controller.playing and all(window.controller.present)


@pytest.mark.qt
def test_single_output_initialization_error_returns_to_compatible_mode(qapp, camera_window, authored_media, tmp_path, monkeypatch):
    from freestyle_video_player.ui import multicam_stage
    owner, window, players = ready(qapp, camera_window, authored_media, tmp_path)
    monkeypatch.setattr(multicam_stage, 'make_video_surface', lambda composite=False: Composite() if composite else QFrame())
    factory = owner._factory
    def create(wid, **kwargs):
        if wid is not None:
            raise RuntimeError('native output unavailable')
        return factory(wid, **kwargs)
    owner._factory = create
    window.one_view.click()
    window.single_gpu.setChecked(True)
    window.sync_output_mode()
    settle(window.controller, players[-2:])
    assert not window._native_single and not window.single_gpu.isChecked()
    assert not window.controller.error
    assert window.controller.controllers[0].can_control
    assert window.controller.project['secondary_visible'] is False
    # A failure reported asynchronously after opening the native VO also
    # returns to compatible output, not just a factory/initialization failure.
    owner._factory = factory
    window.single_gpu.setChecked(True)
    window.sync_output_mode()
    settle(window.controller, players[-2:])
    port = window.controller.controllers[0]
    port.port.events.append(PlayerEvent('error', port.state.generation, 'native VO failed'))
    window.tick()
    window.tick()
    settle(window.controller, players[-2:])
    assert not window._native_single and not window.single_gpu.isChecked()
    assert not window.controller.error


@pytest.mark.qt
def test_note_panel_opens_in_fullscreen_and_saves_the_shared_note(qapp, camera_window, authored_media, tmp_path):
    # The note dialog was replaced by the side panel (redesign stage 3).
    from note_panel_helpers import save_panel
    owner, window, players = ready(qapp, camera_window, authored_media, tmp_path)
    window.create_cut([1, 4], [3, 4])
    pump(qapp, owner, lambda: window.cuts.count() == 1 and not window.pending)
    window.cuts.clearSelection()  # A single cut remains an unambiguous note target.
    window.toggle_fullscreen()
    qapp.processEvents()
    window.toggle_note_panel()
    panel = window.note_panel
    pump(qapp, owner, lambda: panel.note is not None)
    assert panel.isVisible() and owner._note_dialog is None and window.isFullScreen()
    assert window.transport.isVisible() and window.cuts.isVisible() and not window.header.isVisible()
    assert panel.back_to_video.isVisible() and not panel.close_button.isVisible()
    panel.text.setPlainText('Общая заметка двух камер')
    panel.trick.setText('Pan Am')
    save_panel(qapp, owner, panel)
    assert window.project['cuts'][0]['clip']['note']['edited_text'] == 'Общая заметка двух камер'
    window.toggle_note_panel()
    assert not panel.isVisible() and not window.transport.isVisible()
    window.toggle_note_panel()
    pump(qapp, owner, lambda: panel.note is not None and panel.text.toPlainText() == 'Общая заметка двух камер')
    panel.close_panel()


@pytest.mark.qt
def test_export_all_camera_button_needs_no_selection(qapp, camera_window, authored_media, tmp_path, monkeypatch):
    owner, window, players = ready(qapp, camera_window, authored_media, tmp_path)
    for begin, end in (([1, 4], [3, 4]), ([1, 1], [3, 2])):
        window.create_cut(begin, end)
        pump(qapp, owner, lambda: not window.pending)
    window.cuts.clearSelection()
    called = []
    monkeypatch.setattr('freestyle_video_player.ui.multicam_window.QFileDialog.getExistingDirectory', lambda *a: str(tmp_path))
    monkeypatch.setattr(owner.processing, 'export_all_multicam', lambda *a: called.append(a))
    window.export_all_action.trigger()  # «Экспорт…» → «Экспортировать всё…»
    assert called == [(window.project['id'], str(tmp_path))]
    assert not window.cuts.selectedItems()
