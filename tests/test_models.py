import hashlib
import io
import json
import time

import pytest

from freestyle_video_player.adapters import model_store
from freestyle_video_player.application.models import ModelDownloads

FILES = {"model.bin": b"weights" * 1000, "config.json": b"{}", "tokenizer.json": b"{}", "vocabulary.txt": b"a\nb\n"}


def entry(name, data):
    return {"path": name, "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


@pytest.fixture
def store(tmp_path, monkeypatch):
    data = tmp_path / "data"
    bundled = data / "models" / "speech"
    bundled.mkdir(parents=True)
    manifest = {"schema_version": 1, "files": [entry(name, value) for name, value in FILES.items()]}
    (bundled / "manifest.json").write_text(json.dumps(manifest))
    (bundled / "LICENSE").write_text("MIT")
    catalog = {"schema_version": 1, "models": {"speech": {"purpose": "speech", "files": [
        dict(entry(name, value), url="https://example.invalid/" + name) for name, value in FILES.items()]}}}
    (data / "models.json").write_text(json.dumps(catalog))
    monkeypatch.setattr(model_store, "DATA", data)
    return tmp_path / "user-models"


class Server:
    """Serves FILES, honouring Range unless disabled; can corrupt or fail."""

    def __init__(self, ranges=True, corrupt=None, fail_after=None):
        self.ranges, self.corrupt, self.fail_after = ranges, corrupt, fail_after
        self.requests = []

    def __call__(self, request):
        name = request.full_url.rsplit("/", 1)[1]
        data = FILES[name]
        if name == self.corrupt:
            data = b"x" * len(data)
        header = request.get_header("Range")
        self.requests.append((name, header))
        start = int(header[6:-1]) if header and self.ranges else 0
        body = data[start:]
        if self.fail_after is not None and name == "model.bin":
            body, self.fail_after = body[:self.fail_after], None
            response = Response(body, 206 if start else 200, fail=True)
        else:
            response = Response(body, 206 if start else 200)
        return response


class Response(io.BytesIO):
    def __init__(self, body, status, fail=False):
        super().__init__(body)
        self.status, self.fail = status, fail

    def read(self, size=-1):
        block = super().read(size)
        if not block and self.fail:
            raise TimeoutError("connection dropped")
        return block


def test_install_verifies_and_publishes_atomically(store):
    seen = []
    path = model_store.install("speech", store, progress=lambda done, total: seen.append((done, total)), opener=Server())
    assert path == store / "speech" and not (store / "speech.partial").exists()
    assert {item.name for item in path.iterdir()} == set(FILES) | {"manifest.json", "LICENSE"}
    assert model_store.installed("speech", store)
    assert seen[-1] == (model_store.download_size("speech"),) * 2


def test_interrupted_download_resumes_with_range(store):
    with pytest.raises(ValueError):
        model_store.install("speech", store, opener=Server(fail_after=100))
    assert (store / "speech.partial" / "model.bin").stat().st_size == 100
    server = Server()
    model_store.install("speech", store, opener=server)
    assert ("model.bin", "bytes=100-") in server.requests
    assert (store / "speech" / "model.bin").read_bytes() == FILES["model.bin"]


def test_server_without_range_restarts_the_file(store):
    with pytest.raises(ValueError):
        model_store.install("speech", store, opener=Server(fail_after=100))
    model_store.install("speech", store, opener=Server(ranges=False))
    assert (store / "speech" / "model.bin").read_bytes() == FILES["model.bin"]


def test_corrupted_file_is_rejected_and_discarded(store):
    with pytest.raises(ValueError, match="model.bin"):
        model_store.install("speech", store, opener=Server(corrupt="model.bin"))
    assert not (store / "speech").exists()
    assert not (store / "speech.partial" / "model.bin").exists()
    assert not model_store.installed("speech", store)


def test_cancel_keeps_partial_files_for_resume(store):
    with pytest.raises(model_store.DownloadCancelled):
        model_store.install("speech", store, opener=Server(), cancelled=lambda: True)
    assert not (store / "speech").exists()


def test_background_downloads_report_coalesced_progress(store):
    downloads = ModelDownloads(store, install=lambda name, root, **kw: model_store.install(name, root, opener=Server(), **kw))
    assert downloads.missing() == ["speech"]
    downloads.start(["speech"])
    events, deadline = [], time.monotonic() + 10
    while time.monotonic() < deadline and not any(event["kind"] == "models_idle" for event in events):
        events += downloads.poll()
        time.sleep(.01)
    kinds = [event["kind"] for event in events]
    assert "model_installed" in kinds and downloads.missing() == []
    assert downloads.active is None


def test_shipped_catalog_matches_bundled_manifests():
    for name, model in model_store.catalog().items():
        manifest = json.loads((model_store.DATA / "models" / name / "manifest.json").read_text(encoding="utf-8"))
        files = manifest["files"]
        pinned = {item["path"]: item["sha256"] for item in files} if isinstance(files, list) else files
        for item in model["files"]:
            assert item["url"].startswith("https://")
            assert pinned[item["path"]] == item["sha256"]
        assert (model_store.DATA / "models" / name / "LICENSE").is_file()


def wait_idle(downloads):
    events, deadline = [], time.monotonic() + 10
    while time.monotonic() < deadline and not any(event["kind"] == "models_idle" for event in events):
        events += downloads.poll()
        time.sleep(.01)
    return events


def test_model_shipped_with_the_application_is_copied_to_the_data_folder(store, tmp_path):
    """An offline installer's models live in the app folder, which the next installer replaces."""
    shipped = tmp_path / "app" / "models" / "speech"
    shipped.mkdir(parents=True)
    for name, value in FILES.items():
        (shipped / name).write_bytes(value)
    downloads = ModelDownloads(store, install=lambda *a, **k: pytest.fail("no download for a shipped model"))
    downloads.adopt({"speech": shipped})
    assert downloads.copying
    events = wait_idle(downloads)
    installed = [event for event in events if event["kind"] == "model_installed"]
    assert installed and installed[0]["copied"] and downloads.missing() == []
    assert (store / "speech" / "model.bin").read_bytes() == FILES["model.bin"]
    assert not (store / "speech.partial").exists() and not downloads.copying
    downloads.adopt({"speech": shipped})  # Already in the data folder: nothing to do.
    assert downloads.active is None


def test_incomplete_shipped_model_is_not_published(store, tmp_path):
    shipped = tmp_path / "app" / "models" / "speech"
    shipped.mkdir(parents=True)
    for name, value in FILES.items():
        (shipped / name).write_bytes(value[:-1] if name == "model.bin" else value)
    with pytest.raises(ValueError):
        model_store.adopt("speech", shipped, store)
    assert not (store / "speech").exists()
