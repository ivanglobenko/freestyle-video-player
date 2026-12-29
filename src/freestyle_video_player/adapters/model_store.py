"""Download pinned local models into the user's data folder.

Small provenance files (manifest.json, LICENSE) ship with the application;
large weights are fetched from the URLs in data/models.json. Every file is
checked against its pinned size and SHA-256 before the model folder is
published by an atomic rename, so a model folder either validates completely
or does not exist.
"""

import hashlib
import json
import os
from pathlib import Path
import shutil
import ssl
import urllib.request

from freestyle_video_player.application.i18n import tr

DATA = Path(__file__).resolve().parents[1] / "data"
CHUNK = 1024 * 1024


class DownloadCancelled(Exception):
    pass


def catalog():
    value = json.loads((DATA / "models.json").read_text(encoding="utf-8"))
    if value.get("schema_version") != 1:
        raise ValueError(tr("Неизвестный каталог моделей"))
    return value["models"]


def download_size(name):
    return sum(entry["size_bytes"] for entry in catalog()[name]["files"])


def validate(name, folder):
    """Validate a model folder with the same checks the application uses."""
    if catalog()[name]["purpose"] == "speech":
        from freestyle_video_player.adapters.speech import validate_model
        return validate_model(folder)
    from freestyle_video_player.adapters.detection import validate_detector
    return validate_detector(folder)


def installed(name, root):
    """Fast presence check; the full hash check runs when the model is used."""
    folder = Path(root) / name
    if not (folder / "manifest.json").is_file():
        return False
    return all((folder / entry["path"]).is_file() and (folder / entry["path"]).stat().st_size == entry["size_bytes"]
               for entry in catalog()[name]["files"])


def _context():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:  # pragma: no cover - certifi ships with huggingface-hub
        return ssl.create_default_context()


def _sha256(path, cancelled):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for block in iter(lambda: source.read(4 * CHUNK), b""):
            if cancelled():
                raise DownloadCancelled()
            digest.update(block)
    return digest.hexdigest()


def _fetch(entry, target, progress, cancelled, opener):
    """Download one file, resuming a previous partial file when possible."""
    have = target.stat().st_size if target.is_file() else 0
    if have > entry["size_bytes"]:
        target.unlink()
        have = 0
    if have < entry["size_bytes"]:
        request = urllib.request.Request(entry["url"], headers={"User-Agent": "FreestyleVideoPlayer"})
        if have:
            request.add_header("Range", f"bytes={have}-")
        with opener(request) as response:
            status = getattr(response, "status", 200)
            if have and status != 206:
                have = 0  # The server ignored the range; start over.
            with target.open("ab" if have else "wb") as output:
                progress(have)
                while True:
                    if cancelled():
                        raise DownloadCancelled()
                    block = response.read(CHUNK)
                    if not block:
                        break
                    output.write(block)
                    have += len(block)
                    progress(have)
    if target.stat().st_size != entry["size_bytes"] or _sha256(target, cancelled) != entry["sha256"]:
        target.unlink()
        raise ValueError(tr("Загруженный файл повреждён: {v0}. Повторите загрузку").format(v0=entry["path"]))


def _copy(source, target, entry, progress, cancelled):
    with Path(source).open("rb") as reader, Path(target).open("wb") as writer:
        done = 0
        for block in iter(lambda: reader.read(4 * CHUNK), b""):
            if cancelled():
                raise DownloadCancelled()
            writer.write(block)
            done += len(block)
            progress(done)
    if Path(target).stat().st_size != entry["size_bytes"]:
        raise ValueError(tr("Встроенная модель неполная: {v0}").format(v0=entry["path"]))


def adopt(name, source, root, progress=lambda done, total: None, cancelled=lambda: False):
    """Copy a model shipped inside the application into <root>/<name>.

    The offline installers keep models inside the application folder, which an
    update or a lite installer replaces; the copy in the user's data folder
    stays, so later versions find the model without downloading it again.
    """
    root, source = Path(root), Path(source)
    final, partial = root / name, root / (name + ".partial")
    entries = catalog()[name]["files"]
    total, finished = download_size(name), 0
    partial.mkdir(parents=True, exist_ok=True)
    try:
        for entry in entries:
            _copy(source / entry["path"], partial / entry["path"], entry,
                  lambda done: progress(finished + done, total), cancelled)
            finished += entry["size_bytes"]
        for item in (DATA / "models" / name).iterdir():
            shutil.copyfile(item, partial / item.name)
    except OSError as error:
        raise ValueError(tr("Не удалось скопировать модель: {v0}").format(v0=error)) from error
    validate(name, partial)
    if final.exists():
        shutil.rmtree(final)
    os.replace(partial, final)
    progress(total, total)
    return final


def install(name, root, progress=lambda done, total: None, cancelled=lambda: False, opener=None):
    """Download, verify and publish one model as <root>/<name>; return its path."""
    if opener is None:
        context = _context()
        opener = lambda request: urllib.request.urlopen(request, timeout=60, context=context)  # noqa: E731
    root = Path(root)
    final, partial = root / name, root / (name + ".partial")
    entries = catalog()[name]["files"]
    total, finished = download_size(name), 0
    partial.mkdir(parents=True, exist_ok=True)
    try:
        for entry in entries:
            _fetch(entry, partial / entry["path"], lambda done: progress(finished + done, total), cancelled, opener)
            finished += entry["size_bytes"]
    except OSError as error:  # URLError, HTTPError, timeouts and disk errors
        raise ValueError(tr("Не удалось загрузить модель: {v0}").format(v0=getattr(error, "reason", error))) from error
    for item in (DATA / "models" / name).iterdir():
        shutil.copyfile(item, partial / item.name)
    validate(name, partial)
    if final.exists():
        shutil.rmtree(final)
    os.replace(partial, final)
    progress(total, total)
    return final
