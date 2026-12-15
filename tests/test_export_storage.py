import json
from pathlib import Path
from uuid import uuid4

import pytest

from freestyle_video_player.adapters.export import file_sha, write_json
from freestyle_video_player.adapters.export_storage import organize_exports


def legacy_export(root, job_id=None):
    job_id = job_id or uuid4().hex
    folder = root / 'Иван с пробелом' / 'Pan Am'
    folder.mkdir(parents=True)
    names = {'note_audio': 'clip.note.wav', 'frame_times': 'clip.frames.json', 'thumbnail': 'clip.thumb.png'}
    for name in ['clip.mp4', *names.values()]:
        (folder / name).write_bytes(('unchanged bytes: ' + name).encode())
    manifest = {'schema_version': 1, 'kind': 'freestyle-video-player-export', 'job_id': job_id,
                'video': 'clip.mp4', 'note': {'edited_text': 'Общая заметка'}, 'assets': names,
                'files': {name: file_sha(folder / name) for name in ['clip.mp4', *names.values()]}}
    metadata = folder / 'clip.fvp.json'
    write_json(metadata, manifest)
    result = {'video_path': str(folder / 'clip.mp4'), 'video_sha256': manifest['files']['clip.mp4'],
              'metadata_path': str(metadata), 'metadata_sha256': file_sha(metadata), 'verification': {'full_decode': True}}
    return {'id': job_id, 'result': result}, manifest


def assert_hidden_export(root, result):
    metadata = Path(result['metadata_path'])
    manifest = json.loads(metadata.read_text(encoding='utf-8'))
    assert metadata.is_relative_to(root / '.freestyle/assets/exports')
    assert manifest['schema_version'] == 2
    assert all(file_sha(metadata.parent / name) == digest for name, digest in manifest['files'].items())
    assert (metadata.parent / manifest['video']).resolve() == Path(result['video_path'])
    return manifest


def test_existing_exports_move_assets_update_sql_and_survive_reopen(library, tmp_path):
    from test_processing import make_export
    from freestyle_video_player.adapters.library import Library
    repo = library[0]
    root = tmp_path / 'Экспорты с пробелом'
    clip = make_export(repo)
    plan = repo.prepare_export('open-1', [clip], root)[0]
    job, original = legacy_export(root, plan['id'])
    repo.export_result(plan['id'], 'verified', job['result'])
    # Personal files with these extensions are not export sidecars.
    (root / 'my.json').write_text('{}')
    (root / 'my.wav').write_bytes(b'personal recording')
    pending = repo.exports_to_organize(root)
    assert pending['jobs'] == [job]
    organized = organize_exports(root, pending['jobs'])
    assert not organized['errors'] and len(organized['moved']) == 1
    result = organized['moved'][0]['result']
    manifest = assert_hidden_export(root, result)
    assert manifest['note'] == original['note']
    assert file_sha(result['video_path']) == job['result']['video_sha256']
    assert {p.name for p in Path(result['video_path']).parent.iterdir()} == {'clip.mp4'}
    assert (root / 'my.json').is_file() and (root / 'my.wav').is_file()
    repo.commit_export_paths(organized['moved'])
    assert not repo.exports_to_organize(root)['jobs']
    library_root = repo.root
    repo.close()
    reopened = Library(library_root)
    try:
        assert reopened.clip_exports(clip)[0]['result'] == result
    finally:
        reopened.close()


@pytest.mark.parametrize('damage', ['audio', 'video', 'manifest', 'destination', 'outside_path'])
def test_unverifiable_legacy_files_are_never_removed_or_overwritten(tmp_path, damage):
    root = tmp_path / 'exports'
    job, original = legacy_export(root)
    folder = Path(job['result']['video_path']).parent
    if damage in ('audio', 'video'):
        (folder / ('clip.note.wav' if damage == 'audio' else 'clip.mp4')).write_bytes(b'changed')
    elif damage == 'manifest':
        Path(job['result']['metadata_path']).write_text('{}')
    elif damage == 'destination':
        target = root / '.freestyle/assets/exports' / job['id']
        target.mkdir(parents=True)
        (target / 'manifest.json').write_bytes(b'personal file')
    else:
        original['files']['../personal.wav'] = original['files'].pop('clip.note.wav')
        original['assets']['note_audio'] = '../personal.wav'
        Path(job['result']['metadata_path']).write_text(json.dumps(original))
        job['result']['metadata_sha256'] = file_sha(job['result']['metadata_path'])
    before = {p: p.read_bytes() for p in folder.iterdir()}
    result = organize_exports(root, [job])
    assert result['errors'] and not result['moved']
    assert all(p.read_bytes() == data for p, data in before.items())
    if damage == 'destination':
        assert (target / 'manifest.json').read_bytes() == b'personal file'


def test_cancel_after_hidden_publication_and_missing_sql_receipt_can_resume(tmp_path):
    root = tmp_path / 'exports'
    job, _ = legacy_export(root)
    target = root / '.freestyle/assets/exports' / job['id'] / 'manifest.json'
    old = Path(job['result']['metadata_path'])
    def cancel():
        if target.exists():
            raise InterruptedError('cancel after publication')
    with pytest.raises(InterruptedError):
        organize_exports(root, [job], cancel)
    assert old.is_file() and old.with_name('clip.note.wav').is_file()
    result = organize_exports(root, [job])
    assert not result['errors'] and not old.exists()
    assert_hidden_export(root, result['moved'][0]['result'])
    # Simulate process death after cleanup, before SQL gets the new paths.
    repeated = organize_exports(root, [job])
    assert repeated == result


def test_cleanup_failure_preserves_manifest_and_resumes_without_source_audio(tmp_path, monkeypatch):
    root = tmp_path / 'exports'
    job, _ = legacy_export(root)
    old = Path(job['result']['metadata_path'])
    original_unlink = Path.unlink
    def unlink(path, *args, **kwargs):
        if path == old.with_name('clip.frames.json'):
            raise OSError('file is in use')
        return original_unlink(path, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(Path, 'unlink', unlink)
        result = organize_exports(root, [job])
    assert result['errors'] and old.is_file()
    assert not old.with_name('clip.note.wav').exists()
    resumed = organize_exports(root, [job])
    assert not resumed['errors'] and not old.exists()
    assert_hidden_export(root, resumed['moved'][0]['result'])


def test_hidden_directory_cannot_escape_export_root(tmp_path):
    root = tmp_path / 'exports'
    job, _ = legacy_export(root)
    outside = tmp_path / 'outside'
    outside.mkdir()
    (root / '.freestyle').symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError):
        organize_exports(root, [job])
    assert not list(outside.iterdir())
    assert Path(job['result']['metadata_path']).is_file()


def test_windows_hiding_preserves_attributes_and_skips_already_hidden(tmp_path, monkeypatch):
    from freestyle_video_player.adapters import export_storage
    class Function:
        def __init__(self, call):
            self.call = call
        def __call__(self, *args):
            return self.call(*args)
    calls = []
    class Kernel:
        GetFileAttributesW = Function(lambda path: 0x10 | 0x20)
        SetFileAttributesW = Function(lambda *args: calls.append(args) or 1)
    monkeypatch.setattr(export_storage.sys, 'platform', 'win32')
    monkeypatch.setattr(export_storage.C, 'WinDLL', lambda *args, **kw: Kernel(), raising=False)
    export_storage.hide_directory(tmp_path)
    assert calls == [(str(tmp_path), 0x10 | 0x20 | 2)]
    Kernel.GetFileAttributesW = Function(lambda path: 0x10 | 2)
    export_storage.hide_directory(tmp_path)
    assert len(calls) == 1


def test_startup_migration_uses_paused_worker_and_commits_paths_after_navigation(tmp_path):
    from test_export_feedback import Clips, Worker, reply
    from freestyle_video_player.application.processing import ProcessingCoordinator
    clips = Clips(tmp_path)
    coordinator = ProcessingCoordinator(clips)
    coordinator.worker = worker = Worker()
    coordinator.configure({'export_root': str(tmp_path)})
    assert clips.calls[0] == ('exports_to_organize', (str(tmp_path),))
    reply(coordinator, '1', {'root': str(tmp_path), 'jobs': [{'id': 'legacy'}, {'id': 'second'}]})
    coordinator.source_changed()
    assert len(coordinator.queue) == 2 and all(len(task['jobs']) == 1 for task in coordinator.queue)
    coordinator.poll(suspended=True)
    assert coordinator.pause.is_set() and worker.tasks[0]['op'] == 'organize_exports'
    task_id = coordinator.active['id']
    moved = [{'id': 'legacy', 'result': {'metadata_path': 'hidden'}}]
    worker.events = [{'kind': 'processing_done', 'id': task_id, 'result': {'moved': moved, 'errors': []}}]
    coordinator.poll()
    assert clips.calls[-1] == ('commit_export_paths', (moved,))
    reply(coordinator, '2', 1)
    assert coordinator.poll()[0]['kind'] == 'processing_message'


def test_migration_runs_in_the_real_spawned_processing_worker(tmp_path):
    import time
    from freestyle_video_player.application.worker_service import WorkerService
    from freestyle_video_player.workers.processing import processing_main
    root = tmp_path / 'exports'
    job, _ = legacy_export(root)
    worker = WorkerService(processing_main)
    try:
        worker.request({'op': 'organize_exports', 'id': 'migration', 'root': str(root), 'jobs': [job]})
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            events = worker.poll()
            if events:
                assert len(events) == 1 and events[0]['kind'] == 'processing_done', events
                result = events[0]['result']
                assert not result['errors'] and len(result['moved']) == 1
                assert_hidden_export(root, result['moved'][0]['result'])
                return
            time.sleep(.01)
        pytest.fail('Processing worker did not finish export migration')
    finally:
        worker.close()
