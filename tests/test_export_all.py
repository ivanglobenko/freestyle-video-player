from pathlib import Path

import pytest

from test_processing import make_export
from test_multicam import real_project
from test_clip_ui import finish, pump
from conftest import FakePlayer
from freestyle_video_player.application.processing import ProcessingCoordinator
from test_export_feedback import Clips


def test_export_all_recording_includes_other_pages_and_excludes_deleted(library, tmp_path):
    repo, snapshot, _ = library
    ids = [make_export(repo) for _ in range(52)]
    repo.connection.execute('UPDATE clips SET deleted_at=? WHERE id=?', ('test', ids[-1]))
    visible = repo.view_token('open-1')
    assert visible['total_clips'] == 51 and len(visible['clips']) == 50
    plans = repo.prepare_all_export('open-1', tmp_path / 'all')
    assert {p['clip']['id'] for p in plans} == set(ids[:-1])
    assert len(plans) == 51
    assert all(p['source']['id'] == snapshot['source']['id'] for p in plans)


def test_export_all_camera_session_excludes_other_sessions_and_deleted(library, authored_media, tmp_path):
    repo = library[0]
    repo.save_note_settings({'require_trick': False, 'require_description': False})
    value = repo.save_multicam_project(real_project(authored_media, tmp_path))
    cuts = [repo.create_multicam_cut(value['id'], value, [1, 4], [3, 4]) for _ in range(3)]
    repo.delete_multicam_cut(cuts[-1]['id'])
    other = dict(value)
    other.pop('id')
    other = repo.save_multicam_project(other)
    repo.create_multicam_cut(other['id'], other, [1, 4], [3, 4])
    plans = repo.prepare_all_multicam_export(value['id'], tmp_path / 'all-cameras')
    assert len(plans) == 4
    assert {p['pair']['id'] for p in plans} == {c['id'] for c in cuts[:-1]}
    assert {p['pair']['camera'] for p in plans} == {0, 1}


def test_export_all_jobs_still_use_the_shared_progress_and_cancellation(tmp_path):
    clips = Clips(tmp_path)
    coordinator = ProcessingCoordinator(clips)
    request = coordinator.export_all(tmp_path)
    assert clips.calls[-1] == ('prepare_all_export', ('source', str(tmp_path)))
    coordinator.cancel_exports()
    plans = [{'id': 'job1'}, {'id': 'job2'}]
    assert coordinator.consume({'kind': 'repository', 'id': request, 'result': plans})
    assert not coordinator.queue
    assert [call for call in clips.calls if call[0] == 'export_result'] == [
        ('export_result', ('job1', 'cancelled')), ('export_result', ('job2', 'cancelled'))]


@pytest.mark.qt
def test_regular_export_all_button_does_not_require_selection(qapp, authored_media, tmp_path, monkeypatch):
    from freestyle_video_player.ui.window import PlayerWindow
    port = FakePlayer()
    owner = PlayerWindow(tmp_path / 'profile', show_onboarding=False, backend_factory=lambda *a, **kw: port, unified=False)
    owner.show()
    try:
        owner.open_media(authored_media / 'cfr25_lossless.mkv')
        port.ready()
        pump(qapp, owner, lambda: owner.clip_feature.snapshot is not None)
        feature = owner.clip_feature
        service = feature.repository
        def create():
            repo = service.library
            for _ in range(2):
                repo.mark_in(feature.token, {'at': [1, 4], 'origin': [0, 1]})
                repo.create_clip(feature.token, {'at': [3, 4], 'origin': [0, 1]})
        service.executor.submit(create).result(5)
        feature.refresh()
        pump(qapp, owner, lambda: owner.clip_panel.list.count() == 2)
        owner.clip_panel.list.clearSelection()
        owner.processing.settings['export_root'] = str(tmp_path / 'all')
        called = []
        monkeypatch.setattr(owner.processing, 'export_all', lambda root: called.append(root))
        owner.refresh_export_controls()
        assert owner.clip_panel.export_all_button.isEnabled()
        assert not owner.clip_panel.export_button.isEnabled()
        owner.clip_panel.export_all_button.click()
        assert called == [str(tmp_path / 'all')]
        assert not owner.clip_panel.selected_ids()
    finally:
        finish(qapp, owner)
