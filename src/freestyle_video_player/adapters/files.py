"""Local media identity helpers. Quick fingerprints are never deletion proofs."""

from freestyle_video_player.application.i18n import tr

import hashlib
import json
from pathlib import Path


class SourceChanged(ValueError):
    pass


def identify(path):
    path = Path(path).absolute()
    before = path.stat()
    if not path.is_file():
        raise ValueError(tr("Нужен обычный локальный видеофайл"))
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for offset in sorted({0, max(0, before.st_size // 2 - 32768), max(0, before.st_size - 65536)}):
            source.seek(offset)
            digest.update(str(offset).encode() + b":" + source.read(65536))
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise SourceChanged(tr("Исходник изменился во время чтения"))
    return {"path": str(path), "size_bytes": after.st_size, "mtime_ns": after.st_mtime_ns,
            "device": after.st_dev, "file_id": after.st_ino, "quick_sha256": digest.hexdigest()}


def signature(identity):
    return hashlib.sha256(json.dumps({key: value for key, value in identity.items() if key != "path"},
                                    sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def assert_identity(path, expected):
    if signature(identify(path)) != signature(expected):
        raise SourceChanged(tr("Исходник изменён или заменён. Откройте файл заново; сохранённые клипы оставлены в библиотеке."))


def file_sha(path, checkpoint=lambda: None):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            checkpoint()
            digest.update(chunk)
    return digest.hexdigest()
