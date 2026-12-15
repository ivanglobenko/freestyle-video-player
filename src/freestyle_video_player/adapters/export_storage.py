"""Hidden export assets and resumable relocation of registered legacy exports."""

from contextlib import contextmanager
import ctypes as C
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from uuid import uuid4

from freestyle_video_player.application.i18n import tr


def hide_directory(path):
    if sys.platform != 'win32':
        return
    from ctypes import wintypes as W
    kernel = C.WinDLL('kernel32', use_last_error=True)
    kernel.GetFileAttributesW.argtypes, kernel.GetFileAttributesW.restype = [W.LPCWSTR], W.DWORD
    kernel.SetFileAttributesW.argtypes, kernel.SetFileAttributesW.restype = [W.LPCWSTR, W.DWORD], W.BOOL
    attributes = kernel.GetFileAttributesW(str(path))
    if attributes == 0xffffffff:
        raise C.WinError(C.get_last_error())
    if not attributes & 2 and not kernel.SetFileAttributesW(str(path), (attributes & ~0x80) | 2):
        raise C.WinError(C.get_last_error())


def directory(root, relative):
    path = Path(root)
    for part in Path(relative).parts:
        if part in ('..', '.') or Path(part).is_absolute():
            raise ValueError(tr('Некорректный путь служебных файлов экспорта'))
        path = path / part
        if not path.resolve().is_relative_to(root):
            raise ValueError(tr('Некорректный путь служебных файлов экспорта'))
        path.mkdir(exist_ok=True)
    return path


def asset_directory(root, job_id):
    if not re.fullmatch(r'[0-9a-f]{32}', job_id):
        raise ValueError(tr('Некорректный идентификатор экспорта'))
    return directory(root, Path('.freestyle/assets/exports') / job_id)


@contextmanager
def storage_lock(root):
    from freestyle_video_player.adapters.library import LibraryLock
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    hidden = directory(root, '.freestyle')
    hide_directory(hidden)
    lock = LibraryLock(hidden / '.exports.lock')
    try:
        yield hidden
    finally:
        lock.close()


def relative_path(path, base):
    return Path(os.path.relpath(path, base)).as_posix()


def _legacy_manifest(value, job, video):
    files, assets = value['files'], value['assets']
    if (value.get('schema_version') != 1 or value.get('kind') != 'freestyle-video-player-export'
            or value.get('job_id') != job['id'] or value.get('video') != video.name or video.suffix != '.mp4'
            or set(assets) - {'note_audio', 'thumbnail', 'frame_times'} or 'frame_times' not in assets
            or set(files) != {video.name, *assets.values()}):
        raise ValueError(tr('Не удалось проверить прежний экспорт; файлы оставлены на месте'))
    suffixes = {'note_audio': '.note.wav', 'thumbnail': '.thumb.png', 'frame_times': '.frames.json'}
    for name, digest in files.items():
        if (not isinstance(name, str) or '/' in name or '\\' in name or name in ('.', '..')
                or not re.fullmatch(r'[0-9a-f]{64}', digest)):
            raise ValueError(tr('Некорректный путь служебных файлов экспорта'))
    if any(name != video.stem + suffixes[key] for key, name in assets.items()):
        raise ValueError(tr('Не удалось проверить прежний экспорт; файлы оставлены на месте'))
    if job['result'].get('video_sha256') != files[video.name]:
        raise ValueError(tr('Не удалось проверить прежний экспорт; файлы оставлены на месте'))


def _organize_one(root, job, checkpoint):
    from freestyle_video_player.adapters.export import file_sha, publish_copy, write_json
    previous = job['result']
    video, old = Path(previous['video_path']), Path(previous['metadata_path'])
    if (not video.resolve().is_relative_to(root) or not old.resolve().is_relative_to(root)
            or video.is_symlink() or old.is_symlink() or old.parent != video.parent
            or old.name != video.stem + '.fvp.json'):
        raise ValueError(tr('Некорректный путь служебных файлов экспорта'))
    # Create parents, but publish this job's entire asset folder atomically.
    parent = directory(root, '.freestyle/assets/exports')
    if not re.fullmatch(r'[0-9a-f]{32}', job['id']):
        raise ValueError(tr('Некорректный идентификатор экспорта'))
    target = parent / job['id']
    if target.is_symlink() or not target.resolve().is_relative_to(root):
        raise ValueError(tr('Некорректный путь служебных файлов экспорта'))
    if target.exists():
        manifest = json.loads((target / 'manifest.json').read_text(encoding='utf-8'))
        migration = manifest['migration']
        backup = target / 'legacy.fvp.json'
        if (manifest.get('schema_version') != 2 or manifest.get('job_id') != job['id']
                or migration['previous_metadata_path'] != relative_path(old, root)
                or migration['legacy_sha256'] != previous.get('metadata_sha256')
                or file_sha(backup, checkpoint) != migration['legacy_sha256']):
            raise ValueError(tr('Не удалось проверить прежний экспорт; файлы оставлены на месте'))
        legacy = json.loads(backup.read_text(encoding='utf-8'))
    else:
        legacy_bytes = old.read_bytes()
        if hashlib.sha256(legacy_bytes).hexdigest() != previous.get('metadata_sha256'):
            raise ValueError(tr('Не удалось проверить прежний экспорт; файлы оставлены на месте'))
        legacy = json.loads(legacy_bytes)
        _legacy_manifest(legacy, job, video)
        for name, digest in legacy['files'].items():
            path = old.parent / name
            if path.is_symlink() or file_sha(path, checkpoint) != digest:
                raise ValueError(tr('Не удалось проверить прежний экспорт; файлы оставлены на месте'))
        stage = directory(root, Path('.freestyle/staging') / ('migrate-' + job['id'] + '-' + uuid4().hex))
        for name in legacy['assets'].values():
            publish_copy(old.parent / name, stage / name, checkpoint)
        publish_copy(old, stage / 'legacy.fvp.json', checkpoint)
        if file_sha(stage / 'legacy.fvp.json', checkpoint) != previous['metadata_sha256']:
            raise ValueError(tr('Не удалось проверить прежний экспорт; файлы оставлены на месте'))
        video_relative = relative_path(video, target)
        manifest = {**legacy, 'schema_version': 2, 'path_base': 'manifest', 'video': video_relative,
                    'files': {video_relative if name == video.name else name: digest for name, digest in legacy['files'].items()},
                    'migration': {'previous_metadata_path': relative_path(old, root),
                                  'legacy_sha256': file_sha(stage / 'legacy.fvp.json', checkpoint)}}
        manifest['files']['legacy.fvp.json'] = manifest['migration']['legacy_sha256']
        write_json(stage / 'manifest.json', manifest)
        checkpoint()
        if target.exists():
            raise FileExistsError(target)
        os.rename(stage, target)
    _legacy_manifest(legacy, job, video)
    if manifest['video'] != relative_path(video, target):
        raise ValueError(tr('Некорректный путь служебных файлов экспорта'))
    expected = {manifest['video']: legacy['files'][video.name], 'legacy.fvp.json': manifest['migration']['legacy_sha256'],
                **{name: legacy['files'][name] for name in legacy['assets'].values()}}
    if manifest['files'] != expected or manifest['assets'] != legacy['assets']:
        raise ValueError(tr('Не удалось проверить прежний экспорт; файлы оставлены на месте'))
    for name, digest in expected.items():
        path = target / name
        if not path.resolve().is_relative_to(root) or path.is_symlink() or file_sha(path, checkpoint) != digest:
            raise ValueError(tr('Не удалось проверить прежний экспорт; файлы оставлены на месте'))
    # Never remove anything until the complete hidden export verifies. This
    # receipt also repairs SQL paths after a crash between cleanup and commit.
    for name in [*legacy['assets'].values(), old.name]:
        checkpoint()
        path = old.parent / name
        digest = manifest['migration']['legacy_sha256'] if path == old else legacy['files'][name]
        if path.exists():
            if path.is_symlink() or file_sha(path, checkpoint) != digest:
                raise ValueError(tr('Не удалось проверить прежний экспорт; файлы оставлены на месте'))
            path.unlink()
    result = {**previous, 'metadata_path': str(target / 'manifest.json'),
              'metadata_sha256': file_sha(target / 'manifest.json', checkpoint)}
    return {'id': job['id'], 'previous_metadata_path': str(old), 'result': result}


def organize_exports(root, jobs, checkpoint=lambda: None):
    root = Path(root).resolve()
    moved, errors = [], []
    with storage_lock(root):
        for job in jobs:
            checkpoint()
            try:
                moved.append(_organize_one(root, job, checkpoint))
            except InterruptedError:
                raise
            except (OSError, ValueError, TypeError, KeyError) as error:
                errors.append({'path': job['result'].get('metadata_path', ''), 'message': str(error)})
    return {'moved': moved, 'errors': errors}
