from fractions import Fraction
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from freestyle_video_player.adapters.frame_index import BinaryIndex
from freestyle_video_player.adapters.library import Library, RevisionConflict
from freestyle_video_player.adapters.media import preview


def point(seconds):
    value = Fraction(str(seconds))
    return {"at": [value.numerator, value.denominator], "origin": [0, 1]}


def create(repository, begin=0.6, end=2):
    repository.mark_in("open-1", point(begin))
    return repository.create_clip("open-1", point(end))


def test_frame_range_trim_and_undo_survive_a_real_reopen(library):
    repository, snapshot, metadata = library
    saved = create(repository)
    clip = saved["clips"][0]
    original_bounds = clip["bounds"]
    with BinaryIndex(metadata) as index:
        edited = index.bounds(snapshot["source"]["id"], 5, 15)
    changed = repository.trim_clip("open-1", clip["id"], clip["current_revision"], edited)
    assert changed["clips"][0]["bounds"]["end_ordinal"] == 16
    with pytest.raises(RevisionConflict):
        repository.trim_clip("open-1", clip["id"], clip["current_revision"], edited)
    root = repository.root
    repository.close()
    reopened = Library(root)
    try:
        state = reopened.startup()["snapshot"]
        token = state["session"]["open_token"]
        assert state["clips"][0]["bounds"] == edited
        state = reopened.undo(token)
        assert state["clips"][0]["bounds"] == original_bounds
        assert state["clips"][0]["current_revision"] > clip["current_revision"]
        state = reopened.undo(token)
        assert state["clips"] == []
        assert state["session"]["draft"] == point(0.6)
        state = reopened.undo(token)
        assert state["session"]["draft"] is None
        assert reopened.connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert reopened.connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        reopened.close()


def test_equal_in_out_keeps_one_frame_and_retro_uses_next_boundary(library):
    repository, snapshot, metadata = library
    one = create(repository, 0, 0)["clips"][0]
    assert one["bounds"]["end_ordinal"] == 1
    assert Fraction(*one["bounds"]["end_time"]) == Fraction(499, 1000)
    retro = repository.create_clip("open-1", point(2), [1, 1])["clips"][0]
    with BinaryIndex(metadata) as index:
        expected = index.resolve(snapshot["source"]["id"], {"kind": "retro", "out": [2, 1], "duration": [1, 1], "origin": [0, 1]})
    assert retro["bounds"] == expected


def test_failed_clip_commit_keeps_draft_and_no_false_command_or_clip(library):
    repository, snapshot, metadata = library
    repository.mark_in("open-1", point(1))
    before = repository.connection.execute("SELECT count(*) FROM command_log").fetchone()[0]

    def fail(stage):
        if stage == "clip_before_commit":
            raise OSError("disk full")

    repository.fault = fail
    with pytest.raises(OSError):
        repository.create_clip("open-1", point(2))
    repository.fault = lambda stage: None
    state = repository.view(snapshot["session"]["id"])
    assert state["clips"] == [] and state["session"]["draft"] == point(1)
    assert repository.connection.execute("SELECT count(*) FROM command_log").fetchone()[0] == before


def test_reversed_range_and_stale_source_token_are_refused(library):
    repository, snapshot, metadata = library
    repository.mark_in("open-1", point(2))
    with pytest.raises(ValueError, match="раньше"):
        repository.create_clip("open-1", point(1))
    assert repository.view(snapshot["session"]["id"])["session"]["draft"] == point(2)
    repository.bind_source(snapshot["source"]["path"], "open-2")
    with pytest.raises(RevisionConflict):
        repository.create_clip("open-1", point(3))


def test_reopen_does_not_trust_persisted_index_before_revalidation(library):
    repository, snapshot, metadata = library
    repository.bind_source(snapshot["source"]["path"], "open-2")
    repository.mark_in("open-2", point(1))
    pending = repository.create_clip("open-2", point(2))["clips"][0]
    assert pending["precision"] == "pending"
    ready = repository.accept_index("open-2", metadata)["clips"][0]
    assert ready["bounds"] is not None


def test_thumbnail_recovers_after_publish_crash_and_backup_keeps_it(library):
    repository, snapshot, metadata = library
    saved = create(repository)
    clip = saved["clips"][0]
    image = preview(snapshot["source"]["path"], metadata, clip["bounds"]["start"]["display_ordinal"], repository.root / "cache/previews")

    def fail(stage):
        if stage == "thumbnail_after_publish":
            raise RuntimeError("simulated process interruption")

    repository.fault = fail
    with pytest.raises(RuntimeError):
        repository.attach_thumbnail(clip["id"], clip["current_revision"], image)
    root = repository.root
    repository.close()
    recovered = Library(root)
    try:
        state = recovered.startup()["snapshot"]
        thumbnail = Path(state["clips"][0]["thumbnail_path"])
        assert thumbnail.is_file()
        backup = Path(recovered.backup())
        assert (backup / thumbnail.relative_to(root)).read_bytes() == thumbnail.read_bytes()
        connection = sqlite3.connect(backup / "library.sqlite")
        try:
            assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            connection.close()
        assert not json.loads((backup / "manifest.json").read_text(encoding="utf-8"))["source_videos_included"]
    finally:
        recovered.close()


def test_second_process_cannot_write_same_library(library):
    repository, _, _ = library
    code = "from freestyle_video_player.adapters.library import Library,LibraryBusy\nimport sys\ntry: Library(sys.argv[1])\nexcept LibraryBusy: sys.exit(0)\nsys.exit(3)"
    result = subprocess.run([sys.executable, "-c", code, str(repository.root)], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr


def test_replaced_source_gets_separate_revision_and_refuses_old_clip_write(tmp_path, authored_media):
    import shutil
    from freestyle_video_player.adapters.files import SourceChanged

    path = tmp_path / "source.mkv"
    shutil.copyfile(authored_media / "vfr_lossless.mkv", path)
    repository = Library(tmp_path / "Library")
    try:
        original = repository.bind_source(path, "open-1")
        create(repository)
        repository.mark_in("open-1", point(1))
        shutil.copyfile(authored_media / "offset_lossless.mkv", path)
        with pytest.raises(SourceChanged):
            repository.create_clip("open-1", point(2))
        replaced = repository.bind_source(path, "open-2")
        assert replaced["source_changed"] and replaced["clips"] == []
        assert replaced["source"]["id"] != original["source"]["id"]
        assert repository.view(original["session"]["id"])["total_clips"] == 1
    finally:
        repository.close()


def test_clip_page_is_bounded_and_does_not_lose_older_clips(library):
    repository, _, _ = library
    ids = set()
    for _ in range(53):
        ids.add(repository.create_clip("open-1", point(2), [1, 1])["committed_clip_id"])
    first = repository.view_token("open-1")
    second = repository.set_page("open-1", 1)
    assert first["total_clips"] == second["total_clips"] == 53
    assert len(first["clips"]) == 50 and len(second["clips"]) == 3
    assert {clip["id"] for clip in first["clips"] + second["clips"]} == ids


def test_process_exit_during_clip_transaction_recovers_previous_committed_state(library):
    repository, snapshot, _ = library
    original = create(repository)["committed_clip_id"]
    repository.mark_in("open-1", point(3))
    root = repository.root
    repository.close()
    code = """
import os, sys
from freestyle_video_player.adapters.library import Library
def fault(stage):
    if stage == 'clip_before_commit': os._exit(91)
repository = Library(sys.argv[1], fault=fault)
repository.create_clip('open-1', {'at': [4,1], 'origin': [0,1]})
"""
    result = subprocess.run([sys.executable, "-c", code, str(root)], capture_output=True, timeout=10)
    assert result.returncode == 91
    reopened = Library(root)
    try:
        state = reopened.startup()["snapshot"]
        assert [clip["id"] for clip in state["clips"]] == [original]
        assert state["session"]["draft"] == point(3)
        assert state["session"]["dirty_shutdown"]
        assert reopened.connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        reopened.close()


def test_migration_failure_rolls_back_schema_and_future_schema_is_preserved(tmp_path):
    root = tmp_path / "new"

    def fail(stage):
        if stage == "migration_before_commit":
            raise RuntimeError("migration failed")

    with pytest.raises(RuntimeError):
        Library(root, fault=fail)
    connection = sqlite3.connect(root / "library.sqlite")
    assert connection.execute("PRAGMA user_version").fetchone()[0] == 0
    assert connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == []
    connection.close()
    repository = Library(root)
    repository.connection.execute("PRAGMA user_version=999")
    repository.close()
    with pytest.raises(ValueError, match="новой версией"):
        Library(root)
    connection = sqlite3.connect(root / "library.sqlite")
    assert connection.execute("PRAGMA user_version").fetchone()[0] == 999
    connection.close()
