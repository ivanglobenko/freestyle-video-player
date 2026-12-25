from copy import deepcopy

import pytest

from conftest import FakePlayer
from test_clip_ui import pump
from test_multicam import project, real_project
from test_multicam_ui import camera_window, settle
from freestyle_video_player.application.multicam import MulticamController
from freestyle_video_player.application.player import Phase, PlayerController, PlayerEvent
from freestyle_video_player.domain.multicam import activity_navigation


def run(intervals=(), covered=3., start=0., unknown=()):
    return {'intervals': list(intervals), 'unknown_intervals': list(unknown),
            'start': start, 'covered_until': covered, 'state': 'complete'}


def test_activity_skips_across_analyzed_parts_and_applies_camera_offset():
    value = project()
    runs = [run(), run([[1., 2.]])]
    assert activity_navigation(value, 1, runs, 2.) == ('empty', 5.)
    assert activity_navigation(value, 1, runs, 5.2) == ('active', None)


@pytest.mark.parametrize('second', [None, run([[1., 2.]], start=.5), run(covered=0.)])
def test_activity_never_jumps_over_an_unanalyzed_part_or_prefix(second):
    assert activity_navigation(project(), 0, [run(), second], 1.) == ('empty', None)


def test_activity_preserves_unknown_frames_partial_coverage_and_recording_gaps():
    value = project()
    assert activity_navigation(value, 0, [run([[1.01, 1.2]]), run([[1., 2.]])], 1.) == ('empty', None)
    assert activity_navigation(value, 0, [run([[1.01, 1.2], [2., 2.5]]), run()], 1.) == ('empty', None)
    assert activity_navigation(value, 0, [run([[1., 2.]], unknown=[[1., 2.]])], 1.5) == ('unknown', None)
    assert activity_navigation(value, 0, [run(covered=1.), run([[1., 2.]])], .5) == ('empty', None)
    assert activity_navigation(value, 0, [run(covered=1.)], 2.) == ('uncovered', None)
    value['tracks'][0]['parts'][1]['start'] = [4, 1]
    assert activity_navigation(value, 0, [run(), run([[1., 2.]])], 1.) == ('empty', None)
    assert activity_navigation(value, 0, [run(), run()], 3.5) == ('gap', None)


def test_hidden_camera_is_paused_and_does_not_block_loading_or_shared_seeks():
    ports = [FakePlayer(), FakePlayer()]
    controller = MulticamController([PlayerController(p) for p in ports], clock=lambda: 10.)
    value = project()
    value['secondary_visible'] = False
    controller.set_project(value, at=1.2)
    settle(controller, ports)
    assert not ports[1].calls or not any(call[0] == 'load' for call in ports[1].calls)
    controller.play()
    controller.tick()
    assert controller.controllers[0].state.desired_playing
    assert not controller.controllers[1].state.desired_playing
    controller.seek(4.2)
    settle(controller, ports)
    assert controller.indices == [1, None] and not controller.waiting
    controller.show_secondary(True)
    settle(controller, ports)
    assert controller.indices == [1, 1]
    assert controller.controllers[1].state.position == pytest.approx(.2)
    controller.show_secondary(False)
    controller.primary(1)
    settle(controller, ports)
    assert controller.preview_cameras == (1,)
    assert controller.indices == [None, 1]
    controller.begin_alignment()
    settle(controller, ports)
    assert controller.preview_cameras == (0, 1)
    controller.cancel_alignment()
    settle(controller, ports)
    assert controller.preview_cameras == (1,)


@pytest.mark.qt
def test_alignment_sliders_handle_ten_minute_offset_and_independent_part_seeks(qapp):
    from freestyle_video_player.ui.alignment_view import AlignmentView
    from freestyle_video_player.domain.multicam import seconds
    value = project()
    for track in value['tracks']:
        track['parts'][0].update(start=[0, 1], duration=[600, 1])
        track['parts'][1].update(start=[600, 1], duration=[600, 1])
    value['offset'] = [600, 1]
    ports = [FakePlayer(), FakePlayer()]
    controller = MulticamController([PlayerController(p) for p in ports])
    def ready():
        for _ in range(15):
            controller.tick()
            for player, port in zip(controller.controllers, ports):
                state = player.state
                if state.phase == Phase.LOADING:
                    port.ready(state.generation, duration=600)
                elif state.phase == Phase.SEEKING:
                    port.events += [PlayerEvent('property', state.generation, ('time-pos', player._seek_target)),
                                    PlayerEvent('restarted', state.generation, True)]
            if not controller.waiting and not any(port.events for port in ports):
                return
        raise AssertionError('Alignment did not settle')
    controller.set_project(value, at=650)
    ready()
    controller.begin_alignment()
    view = AlignmentView()
    view.start(controller, 0)
    try:
        qapp.processEvents()
        view.sliders[0].setValue(750000)
        view.sliders[1].setValue(150000)
        assert '00:12:30' in view.fields[0].text()
        assert '00:02:30' in view.fields[1].text()
        view.flush_scrubs()
        ready()
        view.refresh()
        assert controller.elapsed(0) == 750 and controller.elapsed(1) == 150
        assert '00:12:30' in view.fields[0].text()
        assert 'часть 2 из 2' in view.files[0].text()
        view.press(1, 60)
        ready()
        assert controller.elapsed(1) == 210 and controller.elapsed(0) == 750
        view.press(1, -60)
        ready()
        # Typed time applies on Enter or leaving the field; there is no «Показать».
        view.fields[1].setText('00:02:40')
        view.fields[1].editingFinished.emit()
        ready()
        assert controller.elapsed(1) == 160
        view.fields[1].setText('00:02:30')
        view.fields[1].editingFinished.emit()
        ready()
        view.refresh()
        assert view.apply.isEnabled() and '00:10:00' in view.shift.text()
        assert seconds(controller.align_current(view.primary())['offset']) == 600
    finally:
        view.stop()


def test_multicam_reuses_ordinary_analysis_without_changing_active_tokens(library, authored_media, tmp_path):
    from freestyle_video_player.workers.multicam import probe_recording
    from freestyle_video_player.domain.multicam import track_from_recordings
    repo, snapshot, _ = library
    original = deepcopy(repo.view_token('open-1')['session'])
    value = real_project(authored_media, tmp_path)
    value['tracks'][0] = track_from_recordings([probe_recording(snapshot['source']['path'])])
    saved = repo.save_multicam_project(value)
    config = {'before': 0., 'after': 0., 'merge_gap': 0., 'sample_hz': 4.}
    ordinary = repo.start_analysis('open-1', config, 'a' * 64)
    repo.save_analysis_config('open-1', config)
    done = repo.analysis_chunk(ordinary['id'], [{'time': i / 4, 'score': .8 if i == 5 else 0.} for i in range(9)], 2., 'complete')
    loaded = repo.multicam_activity(saved['id'], 0)
    assert loaded[0]['run']['id'] == ordinary['id']
    again = repo.start_multicam_analysis(saved['id'], 0, 0, config, 'a' * 64)
    assert again['cache_hit'] and again['intervals'] == done['intervals']
    assert repo.view_token('open-1')['session'] == original
    # Changed config cannot reuse old detection coverage.
    repo.start_multicam_analysis(saved['id'], 0, 0, {**config, 'threshold': .7}, 'a' * 64)
    assert repo.multicam_activity(saved['id'], 0)[0]['run']['intervals'] == []


@pytest.mark.qt
def test_hidden_view_keeps_paired_cut_and_persists_visibility(qapp, camera_window, authored_media, tmp_path):
    owner, window, players = camera_window
    window.save_project(real_project(authored_media, tmp_path))
    pump(qapp, owner, lambda: window.project is not None and not window.pending and not window.analysis.busy)
    settle(window.controller, players[1:])
    window.secondary.setChecked(False)
    pump(qapp, owner, lambda: not window.pending)
    settle(window.controller, players[1:])
    assert not window.stage.cards[1].isVisible()
    assert window.stage.cards[0].geometry() == window.stage.rect()
    window.create_cut([1, 4], [3, 4])
    pump(qapp, owner, lambda: window.cuts.count() == 1 and not window.pending)
    cut = window.project['cuts'][0]
    assert len(cut['spans']) == 2
    repo = owner.clip_feature.repository.library
    owner.clip_feature.repository.executor.submit(repo.save_note_settings, {'require_trick': False, 'require_description': False}).result(5)
    plans = owner.clip_feature.repository.executor.submit(repo.prepare_multicam_export, [cut['id']], tmp_path / 'paired').result(5)
    assert [p['pair']['camera'] for p in plans] == [0, 1]
    saved = owner.clip_feature.repository.executor.submit(repo.multicam_project, window.project['id']).result(5)
    assert saved['secondary_visible'] is False
    window.close()
    pump(qapp, owner, lambda: owner._multicam_window is None)
    owner.open_multicam()
    window = owner._multicam_window
    pump(qapp, owner, lambda: window.project is not None and not window.pending and not window.analysis.busy)
    settle(window.controller, players[3:])
    assert not window.secondary.isChecked() and not window.stage.cards[1].isVisible()
    window.alignment()
    settle(window.controller, players[3:])
    assert window.stage.cards[1].isVisible() and not window.transport.isVisible()
    # Cancel brings back the previous view: one camera.
    window.finish_alignment(False)
    assert window.controller.project['secondary_visible'] is False
    assert not window.stage.cards[1].isVisible() and window.transport.isVisible()
    window.toggle_fullscreen()
    qapp.processEvents()
    assert not window.stage.cards[1].isVisible()
    window.secondary.setChecked(True)
    settle(window.controller, players[3:])
    assert window.stage.cards[1].isVisible()


@pytest.mark.qt
def test_dual_activity_seek_moves_both_cameras_and_stops_while_marking(qapp, camera_window, authored_media, tmp_path):
    owner, window, players = camera_window
    window.save_project(real_project(authored_media, tmp_path))
    pump(qapp, owner, lambda: window.project is not None and not window.pending and not window.analysis.busy)
    settle(window.controller, players[1:])
    window.analysis.runs[0] = [run([[1., 2.]]), run()]
    window.activity_mode.setCurrentIndex(window.activity_mode.findData('skip'))
    pump(qapp, owner, lambda: not window.pending)
    window.controller.play()
    window.controller.tick()
    window.apply_activity()
    assert window.controller.position == pytest.approx(1., abs=.05)
    settle(window.controller, players[1:])
    assert [c.state.position for c in window.controller.controllers] == [1., 1.]
    window.seek(.2)
    settle(window.controller, players[1:])
    window.draft = [1, 5]
    window.apply_activity()
    assert window.controller.position < .3
    window.draft = None
    window.controller.pause()
    window.activity_mode.setCurrentIndex(window.activity_mode.findData('speed'))
    pump(qapp, owner, lambda: not window.pending)
    window.controller.play()
    window.controller.tick()
    window.apply_activity()
    assert window.controller.speed == 8.
    window.mark_in()
    assert window.controller.speed == window.speed.currentData() == 1.


def test_presence_on_the_scale_merges_cameras_and_stops_at_checked_time():
    from freestyle_video_player.domain.multicam import presence_spans
    value = project()  # camera 2 starts 1 s later
    runs = [[run([[.5, 1.]]), run([[2.5, 5.]], covered=2.8)], [run([[0., .8]]), None]]
    assert presence_spans(value, runs, [0, 1]) == [(.5, 1.8), (5.5, 5.8)]
    assert presence_spans(value, runs, [1]) == [(1., 1.8)]
    assert presence_spans(value, runs, []) == []


@pytest.mark.qt
def test_scale_highlights_where_the_analysis_saw_a_kayaker(qapp, camera_window, authored_media, tmp_path):
    owner, window, players = camera_window
    window.auto_voice.setChecked(False)
    window.save_project(real_project(authored_media, tmp_path))
    pump(qapp, owner, lambda: window.project is not None and not window.pending and not window.analysis.busy)
    window.update_presence()
    assert window.slider.presence == []
    window.analysis.runs[0][0] = run([[.25, .5]], covered=1.)
    window.update_presence()
    assert window.slider.presence == [(250, 500)]
    window.fullscreen_bar.sync()
    assert window.fullscreen_bar.slider.presence == [(250, 500)]
    window.slider.grab()  # paints the line without errors
    window.analysis.invalid.add(0)  # the source changed: its old results are not shown
    window.update_presence()
    assert window.slider.presence == []
