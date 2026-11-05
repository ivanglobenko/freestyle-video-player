import time
from pathlib import Path

import pytest

from freestyle_video_player.application.clips import ClipCoordinator
from freestyle_video_player.application.repository_service import RepositoryService


def drain(service, predicate, timeout=15):
    events = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        events.extend(service.poll())
        if predicate(events):
            return events
        time.sleep(0.01)
    raise AssertionError(f"Timed out: {events[-5:]}")


def close(coordinator, checkpoint=None):
    coordinator.close(checkpoint)
    drain(coordinator, lambda events: coordinator.closed)
    coordinator.stop_media()


def test_spawn_workflow_commits_real_clip_thumbnail_and_restores_session(authored_media, tmp_path):
    coordinator = ClipCoordinator(tmp_path / "Library", prepare_index=True)
    try:
        coordinator.open(authored_media / "vfr_lossless.mkv")
        coordinator.mark_in({"at": [3, 5], "origin": [0, 1]})
        coordinator.finish({"at": [2, 1], "origin": [0, 1]})
        events = drain(coordinator, lambda events: coordinator.snapshot and coordinator.snapshot["clips"] and
                       coordinator.snapshot["clips"][0]["thumbnail_path"] and coordinator.snapshot["clips"][0]["bounds"])
        assert not [event for event in events if event["kind"] in ("error", "library_error", "media_error")]
        clip = coordinator.snapshot["clips"][0]
        assert clip["bounds"]["start"]["display_ordinal"] == 4
        assert clip["bounds"]["last"]["display_ordinal"] == 20
        assert Path(clip["thumbnail_path"]).is_file()
        assert coordinator.media.process.pid is not None
        coordinator.mark_in({"at": [3, 1], "origin": [0, 1]})
        close(coordinator, {"token": coordinator.token, "position": [7, 2], "speed": 0.5, "retro": [30, 1]})
        reopened = ClipCoordinator(tmp_path / "Library")
        try:
            events = drain(reopened, lambda values: any(event["kind"] == "startup" for event in values))
            snapshot = next(event["snapshot"] for event in events if event["kind"] == "startup")
            assert snapshot["session"]["position"] == [7, 2]
            assert snapshot["session"]["speed"] == 0.5 and snapshot["session"]["retro"] == [30, 1]
            assert snapshot["session"]["draft"]["at"] == [3, 1]
            assert not snapshot["session"]["dirty_shutdown"]
            assert snapshot["clips"][0]["id"] == clip["id"] and snapshot["can_undo"]
        finally:
            close(reopened)
    finally:
        if not coordinator.closed:
            close(coordinator)


def test_default_workflow_saves_thumbnail_and_verified_source_without_full_decode(authored_media, tmp_path):
    coordinator = ClipCoordinator(tmp_path / "Library")
    try:
        coordinator.open(authored_media / "vfr_lossless.mkv")
        drain(coordinator, lambda events: coordinator.snapshot and coordinator.snapshot["source"]["sha256"])
        coordinator.mark_in({"at": [3, 5], "origin": [0, 1]})
        coordinator.finish({"at": [2, 1], "origin": [0, 1]})
        events = drain(coordinator, lambda events: coordinator.snapshot["clips"] and
                       coordinator.snapshot["clips"][0]["thumbnail_path"])
        assert not [event for event in events if event["kind"] in ("error", "library_error", "media_error")]
        clip = coordinator.snapshot["clips"][0]
        assert clip["bounds"] is None and clip["precision"] == "pending"
        assert clip["observed"]["in"] == [3, 5] and clip["observed"]["out"] == [2, 1]
        assert Path(clip["thumbnail_path"]).is_file()
        assert coordinator.metadata["frame_count"] == 0
        assert not list((coordinator.root / "cache/frame-index").glob("*.bin"))
        # Reopening also retains the time marks and image without building an index.
        coordinator.open(authored_media / "vfr_lossless.mkv")
        drain(coordinator, lambda events: coordinator.snapshot and coordinator.snapshot["clips"])
        assert coordinator.snapshot["clips"][0]["thumbnail_path"] == clip["thumbnail_path"]
    finally:
        close(coordinator)


def test_failed_timestamp_preview_keeps_saved_clip_and_reports_unavailable_image(authored_media, tmp_path):
    coordinator = ClipCoordinator(tmp_path / "Library")
    try:
        coordinator.open(authored_media / "vfr_lossless.mkv")
        drain(coordinator, lambda events: coordinator.snapshot and coordinator.metadata)
        coordinator.retro({"at": [1000, 1], "origin": [0, 1]}, [2, 1])
        drain(coordinator, lambda events: coordinator.snapshot["clips"] and
              coordinator.snapshot["clips"][0].get("thumbnail_error"))
        clip = coordinator.snapshot["clips"][0]
        assert clip["observed"]["out"] == [1000, 1] and clip["bounds"] is None
        assert not clip["thumbnail_path"] and "миниатюр" in clip["thumbnail_error"].lower()
        assert not list((coordinator.root / "cache/frame-index").glob("*.bin"))
    finally:
        close(coordinator)


def test_rapid_open_cancels_old_generation_without_polluting_new_view(authored_media, tmp_path):
    coordinator = ClipCoordinator(tmp_path, prepare_index=True)
    try:
        coordinator.open(authored_media / "vfr_lossless.mkv")
        old = coordinator.token
        coordinator.mark_in({"at": [1, 1], "origin": [0, 1]})
        coordinator.finish({"at": [2, 1], "origin": [0, 1]})
        coordinator.open(authored_media / "cfr60_bframes.mp4")
        events = drain(coordinator, lambda events: coordinator.metadata and coordinator.metadata.get("sha256") and
                       coordinator.snapshot and coordinator.snapshot["index"] and coordinator.snapshot["index"].get("sha256"))
        assert coordinator.token != old
        assert coordinator.snapshot["clips"] == []
        assert coordinator.metadata["frame_count"] == 120
        assert coordinator.snapshot["source"]["path"].endswith("cfr60_bframes.mp4")
        assert not [event for event in events if event["kind"] in ("error", "library_error", "media_error")]
        coordinator.open(authored_media / "vfr_lossless.mkv")
        drain(coordinator, lambda events: coordinator.snapshot and coordinator.snapshot["total_clips"] == 1)
        assert coordinator.snapshot["clips"][0]["observed"]["out"] == [2, 1]
    finally:
        close(coordinator)


def test_failed_outstanding_write_prevents_clean_close_and_allows_retry(authored_media, tmp_path):
    service = RepositoryService(tmp_path)
    drain(service, lambda events: any(event["operation"] == "startup" for event in events))
    service.submit("bind_source", authored_media / "vfr_lossless.mkv", "token")
    drain(service, lambda events: any(event["operation"] == "bind_source" for event in events))
    # OUT without IN fails in the owner thread, immediately followed by close.
    service.submit("create_clip", "token", {"at": [2, 1], "origin": [0, 1]})
    service.close_async({"token": "token", "position": [2, 1], "speed": 1, "retro": [20, 1]})
    events = drain(service, lambda events: any(event["operation"] == "close" for event in events))
    closed = next(event for event in events if event["operation"] == "close")
    assert "error" in closed and service.library.connection is not None
    service.finish_close(False)
    service.submit("mark_in", "token", {"at": [1, 1], "origin": [0, 1]})
    service.submit("create_clip", "token", {"at": [2, 1], "origin": [0, 1]})
    service.close_async()
    events = drain(service, lambda events: any(event["operation"] == "close" for event in events))
    assert "error" not in next(event for event in events if event["operation"] == "close")
    service.finish_close(True)
    assert service.closed


def test_relink_rejects_other_bytes_and_accepts_same_source_at_new_path(authored_media, tmp_path):
    import shutil

    original = tmp_path / "original.mkv"
    moved = tmp_path / "moved.mkv"
    shutil.copyfile(authored_media / "vfr_lossless.mkv", original)
    coordinator = ClipCoordinator(tmp_path / "Library")
    try:
        coordinator.open(original)
        drain(coordinator, lambda events: coordinator.snapshot and coordinator.snapshot["source"]["sha256"])
        source_id = coordinator.snapshot["source"]["id"]
        coordinator.mark_in({"at": [1, 1], "origin": [0, 1]})
        coordinator.finish({"at": [2, 1], "origin": [0, 1]})
        drain(coordinator, lambda events: coordinator.snapshot["total_clips"] == 1)
        coordinator.relink(authored_media / "offset_lossless.mkv")
        drain(coordinator, lambda events: any(event["kind"] == "media_error" for event in events))
        assert coordinator.snapshot["source"]["path"] == str(original)
        assert not coordinator.source_valid
        original.rename(moved)
        coordinator.relink(moved)
        events = drain(coordinator, lambda events: any(event["kind"] == "relinked" for event in events))
        assert coordinator.source_valid and coordinator.snapshot["source"]["id"] == source_id
        assert coordinator.snapshot["source"]["path"] == str(moved)
        assert coordinator.snapshot["total_clips"] == 1
        assert not [event for event in events if event["kind"] == "error"]
    finally:
        close(coordinator)
