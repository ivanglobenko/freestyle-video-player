from copy import deepcopy
from fractions import Fraction as F
import json
from pathlib import Path
import shutil

import av
import pytest

from freestyle_video_player.domain.multicam import (automatic_offset, bounds, camera_time, clock_text,
    cut_spans, locate, parse_clock, track_from_recordings, validate_project)


def recording(name, duration=3, date=100):
    return {"path": "/" + name, "identity": {"path": "/" + name}, "duration": [duration, 1],
            "recorded_at": date, "origin": [0, 1], "rate": [25, 1]}


def project():
    tracks = [track_from_recordings([recording("a1"), recording("a2", date=103)]),
              track_from_recordings([recording("b1", date=101), recording("b2", date=104)])]
    return validate_project({"tracks": tracks, "offset": automatic_offset(tracks), "name": "Training"})


def test_camera_creation_times_and_half_open_part_boundaries():
    value = project()
    assert bounds(value) == (0, 7)
    assert locate(value, 0, F(3)) == (1, 0)
    assert locate(value, 1, F(3)) == (0, 2)
    assert locate(value, 1, F(1, 2)) is None
    assert camera_time(value, 1, 1, F(1, 2)) == F(9, 2)
    spans = cut_spans(value, F(5, 2), F(9, 2))
    assert len(spans[0]) == len(spans[1]) == 2
    assert spans[0][0]["begin"] == [5, 2] and spans[1][1]["end"] == [1, 2]
    # Camera 2 starts at 1 s: the fragment keeps camera 1 alone.
    only_first = cut_spans(value, 0, 2)
    assert len(only_first[0]) == 1 and only_first[1] == []
    with pytest.raises(ValueError, match="ни одной камеры"):
        cut_spans(value, -2, 0)


def test_real_recording_gaps_are_not_silently_concatenated():
    gap = track_from_recordings([recording("a1"), recording("a2", date=105)], continuous=False)
    value = project()
    value["tracks"][0] = gap
    assert locate(value, 0, 4) is None
    only_second = cut_spans(value, 2, 6)
    assert only_second[0] == [] and only_second[1]
    missing = recording("no-date", date=None)
    with pytest.raises(ValueError, match="время съёмки"):
        track_from_recordings([missing], False)


def test_real_calendar_dates_are_subtracted_before_applying_duration_limits():
    a = track_from_recordings([recording("a", date=1577923200.0), recording("a2", date=1577923205.0)], False)
    b = track_from_recordings([recording("b", date=1577923200.2)])
    assert automatic_offset([a, b]) == [1, 5]
    assert a["parts"][1]["start"] == [5, 1]


@pytest.mark.parametrize("text,expected", [("00:16:40.125", F(8001, 8)), ("-00:00:01.5", F(-3, 2)),
                                         ("25:00:00", F(90000)), ("0.04", F(1, 25))])
def test_alignment_clock_supports_subframes_sign_and_long_recordings(text, expected):
    assert parse_clock(text) == expected
    assert parse_clock(clock_text(expected, True)) == expected


@pytest.mark.parametrize("text", ["NaN", "01:60:00", "1/0", "01:-10", "0.5:00", "", "1:2:3:4"])
def test_bad_alignment_time_is_rejected(text):
    with pytest.raises(ValueError):
        parse_clock(text)


def real_project(authored_media, tmp_path):
    from freestyle_video_player.workers.multicam import probe_recording
    tracks = []
    for camera in ("a", "b"):
        items = []
        for index in (1, 2):
            path = tmp_path / f"{camera}{index}.mkv"
            shutil.copyfile(authored_media / "cfr25_lossless.mkv", path)
            item = probe_recording(path)
            item["recorded_at"] = 100 + (index - 1) * 3
            items.append(item)
        tracks.append(track_from_recordings(items))
    return validate_project({"name": "Two cameras", "tracks": tracks, "offset": [0, 1]})


@pytest.mark.media
def test_atomic_pair_crosses_parts_exports_two_videos_and_survives_reopen(authored_media, tmp_path):
    from freestyle_video_player.adapters.library import Library
    from freestyle_video_player.adapters.export import export_clip, file_sha
    value = real_project(authored_media, tmp_path)
    repository = Library(tmp_path / "Library")
    try:
        saved = repository.save_multicam_project(value)
        duration = F(*value["tracks"][0]["parts"][0]["duration"])
        begin, end = duration - F(1, 2), duration + F(1, 2)
        originals = {p["path"]: file_sha(p["path"]) for t in value["tracks"] for p in t["parts"]}
        cut = repository.create_multicam_cut(saved["id"], saved, begin, end)
        note = repository.note_for_clip(cut["clip"]["id"])
        repository.edit_note(note["id"], note["revision"], "Иван, луп", {"athlete": "Иван", "trick": "Loop"})
        plans = repository.prepare_multicam_export([cut["id"]], tmp_path / "exports")
        assert len(plans) == 2 and plans[0]["note"] == plans[1]["note"]
        results = [export_clip(plan) for plan in plans]
        for camera, result in enumerate(results):
            with av.open(result["video_path"]) as output:
                frames = list(output.decode(video=0))
                assert frames[0].pts == 0
                assert abs(float(output.duration / av.time_base) - 1) < .002
                # The IN point falls halfway through a source frame. Retain
                # that frame at t=0, then preserve the remaining VFR timestamps.
                assert len(frames) == 26
            assert f"_cam{camera + 1}_" in result["video_path"]
            manifest = json.loads(Path(result["metadata_path"]).read_text(encoding="utf-8"))
            assert manifest["pair"]["id"] == cut["id"] and manifest["note"]["fields"]["athlete"] == "Иван"
            assert manifest["verification"]["video_pts_verified"]
            timeline = json.loads((Path(result["metadata_path"]).parent / manifest["assets"]["frame_times"]).read_text(encoding="utf-8"))
            assert len(timeline["parts"]) == 2
        assert originals == {p: file_sha(p) for p in originals}
        # A later alignment change does not alter the cut/export snapshots.
        saved["offset"] = [5, 1]
        repository.save_multicam_project(saved)
        assert repository.multicam_cut(cut["id"])["timeline"]["offset"] == [0, 1]
        repository.close()
        repository = Library(tmp_path / "Library")
        assert repository.multicam_project(saved["id"])["cuts"][0]["id"] == cut["id"]
        assert repository.connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        repository.close()


def test_failed_paired_cut_keeps_draft_and_creates_neither_camera(authored_media, tmp_path):
    from freestyle_video_player.adapters.library import Library
    repository = Library(tmp_path / "Library")
    try:
        saved = repository.save_multicam_project({**real_project(authored_media, tmp_path), "draft": [1, 4]})
        def fail(stage):
            if stage == "multicam_cut_before_commit":
                raise OSError("disk full")
        repository.fault = fail
        with pytest.raises(OSError):
            repository.create_multicam_cut(saved["id"], saved, F(1, 4), F(3, 4))
        assert repository.multicam_project(saved["id"])["draft"] == [1, 4]
        assert not repository.multicam_project(saved["id"])["cuts"]
        assert repository.connection.execute("SELECT count(*) FROM clips").fetchone()[0] == 0
    finally:
        repository.close()


@pytest.mark.media
def test_joined_camera_audio_has_correct_origin_and_silence_at_missing_audio_prefix(tmp_path):
    import numpy as np
    from frame_oracle import picture
    from freestyle_video_player.adapters.library import Library
    from freestyle_video_player.adapters.export import export_clip
    from freestyle_video_player.workers.multicam import probe_recording
    tracks = []
    for camera in ("a", "b"):
        parts = []
        for part in range(2):
            path = tmp_path / f"{camera}{part}.mkv"
            with av.open(str(path), "w") as container:
                video = container.add_stream("ffv1", rate=25)
                video.width, video.height, video.pix_fmt = 320, 180, "bgr0"
                video.time_base = video.codec_context.time_base = F(1, 1000)
                audio = container.add_stream("pcm_s16le", rate=48000)
                audio.layout = "mono"
                for index in range(50):
                    frame = av.VideoFrame.from_image(picture(index))
                    frame.pts, frame.time_base = 15000 + index * 40, F(1, 1000)
                    for packet in video.encode(frame):
                        container.mux(packet)
                    pts = 15 * 48000 + 6000 + index * 1920
                    data = (np.sin(2 * np.pi * 440 * (np.arange(1920) + pts) / 48000) * 12000).astype(np.int16)[None]
                    sound = av.AudioFrame.from_ndarray(data, format="s16", layout="mono")
                    sound.pts, sound.time_base, sound.sample_rate = pts, F(1, 48000), 48000
                    for packet in audio.encode(sound):
                        container.mux(packet)
                for stream in (video, audio):
                    for packet in stream.encode():
                        container.mux(packet)
            info = probe_recording(path)
            assert info["duration"] == [2, 1] and info["origin"] == [15, 1]
            parts.append(info)
        tracks.append(track_from_recordings(parts))
    repository = Library(tmp_path / "Library")
    try:
        repository.save_note_settings({"require_trick": False, "require_description": False, "default_athlete": "Без имени"})
        project = repository.save_multicam_project({"tracks": tracks, "offset": [0, 1]})
        cut = repository.create_multicam_cut(project["id"], project, F(3, 2), F(5, 2))
        for plan in repository.prepare_multicam_export([cut["id"]], tmp_path / "exports"):
            result = export_clip(plan)
            verification = result["verification"]
            assert verification["audio_input"]["samples"] == 48000
            assert verification["audio_input"]["silence_samples"] == 6000
            values, times = [], []
            with av.open(result["video_path"]) as container:
                for frame in container.decode(audio=0):
                    values.extend(frame.to_ndarray()[0])
                    times.extend(float(frame.pts * frame.time_base) + np.arange(frame.samples) / 48000)
            values, times = np.array(values), np.array(times)
            signal = (times > .05) & (times < .45) | (times > .68) & (times < .95)
            assert np.corrcoef(values[signal], np.sin(2 * np.pi * 440 * (times[signal] + 1.5)))[0, 1] > .98
            assert np.sqrt(np.mean(values[(times > .54) & (times < .59)] ** 2)) < .003
    finally:
        repository.close()


@pytest.mark.parametrize("source_name", ["vfr_lossless.mkv", "offset_lossless.mkv", "cfr60_bframes.mp4"])
def test_two_camera_export_preserves_vfr_source_frames_and_common_duration(authored_media, tmp_path, source_name):
    from freestyle_video_player.adapters.library import Library
    from freestyle_video_player.adapters.export import export_clip
    from freestyle_video_player.workers.multicam import probe_recording
    from verify_frame_oracle import read_picture_id
    tracks = []
    for camera in ("a", "b"):
        path = tmp_path / f"{camera}{Path(source_name).suffix}"
        shutil.copyfile(authored_media / source_name, path)
        tracks.append(track_from_recordings([probe_recording(path)]))
    repository = Library(tmp_path / "Library")
    try:
        repository.save_note_settings({"require_trick": False, "require_description": False, "default_athlete": "Без имени"})
        project = repository.save_multicam_project({"tracks": tracks, "offset": [1, 10]})
        cut = repository.create_multicam_cut(project["id"], project, F(1, 2), F(3, 2))
        for plan in repository.prepare_multicam_export([cut["id"]], tmp_path / "exports"):
            result = export_clip(plan)
            meta = json.loads(Path(result["metadata_path"]).read_text(encoding="utf-8"))
            frames = json.loads((Path(result["metadata_path"]).parent / meta["assets"]["frame_times"]).read_text(encoding="utf-8"))
            source = frames["parts"][0]
            selected = set(source["resolved"]["pts"])
            expected = []
            with av.open(plan["source"]["path"]) as container:
                for frame in container.decode(video=0):
                    if frame.pts in selected:
                        expected.append(read_picture_id(frame.to_image()))
            with av.open(result["video_path"]) as container:
                assert [read_picture_id(frame.to_image()) for frame in container.decode(video=0)] == expected
            assert result["verification"]["duration"] == [1, 1]
    finally:
        repository.close()


def test_source_replacement_and_cancel_do_not_publish_a_completed_pair(authored_media, tmp_path):
    from freestyle_video_player.adapters.library import Library
    from freestyle_video_player.adapters.export import export_clip, file_sha
    repository = Library(tmp_path / "Library")
    try:
        repository.save_note_settings({"require_trick": False, "require_description": False, "default_athlete": "Без имени"})
        project = repository.save_multicam_project(real_project(authored_media, tmp_path))
        cut = repository.create_multicam_cut(project["id"], project, F(1, 2), F(3, 2))
        plan = repository.prepare_multicam_export([cut["id"]], tmp_path / "exports")[0]
        original = file_sha(plan["source"]["path"])
        checks = [0]
        def cancel():
            checks[0] += 1
            if checks[0] > 30:
                raise InterruptedError("cancel")
        with pytest.raises(InterruptedError):
            export_clip(plan, cancel)
        assert file_sha(plan["source"]["path"]) == original
        assert not list((tmp_path / 'exports/.freestyle/assets/exports').glob('*/manifest.json'))
        Path(project["tracks"][1]["parts"][0]["path"]).write_bytes(b"replaced")
        with pytest.raises(ValueError, match="изменён"):
            repository.create_multicam_cut(project["id"], project, F(1, 2), F(3, 2))
        assert len(repository.multicam_project(project["id"])["cuts"]) == 1
    finally:
        repository.close()


def test_multicam_registration_preserves_current_single_camera_token_and_draft(library, authored_media, tmp_path):
    from freestyle_video_player.workers.multicam import probe_recording
    repository, snapshot, _ = library
    repository.mark_in("open-1", {"at": [3, 5], "origin": [0, 1]})
    first = probe_recording(snapshot["source"]["path"])
    second_path = tmp_path / "other-camera.mkv"
    shutil.copyfile(authored_media / "vfr_lossless.mkv", second_path)
    second = probe_recording(second_path)
    project = repository.save_multicam_project({"tracks": [track_from_recordings([first]), track_from_recordings([second])], "offset": [0, 1]})
    repository.create_multicam_cut(project["id"], project, F(1, 2), F(3, 2))
    current = repository.view_token("open-1")
    assert current["session"]["id"] == snapshot["session"]["id"]
    assert current["session"]["draft"]["at"] == [3, 5]
    assert repository.startup()["snapshot"]["session"]["id"] == snapshot["session"]["id"]


def test_schema_three_upgrade_is_backed_up_and_rolls_back_atomically(tmp_path):
    import hashlib
    from importlib.resources import files
    import sqlite3
    from freestyle_video_player.adapters.library import APPLICATION_ID, Library, SCHEMA_VERSION
    root = tmp_path / "Library"
    root.mkdir()
    with sqlite3.connect(root / "library.sqlite") as connection:
        for number, name in ((1, "0001_core"), (2, "0002_notes"), (3, "0003_processing")):
            script = files("freestyle_video_player.adapters").joinpath(f"migrations/{name}.sql").read_text()
            connection.executescript(script)
            connection.execute("INSERT INTO schema_migrations VALUES(?,?,?,?,?)", (number, name, hashlib.sha256(script.encode()).hexdigest(), "0.7.1", "fixture"))
        connection.execute("INSERT INTO settings VALUES('keep-me','42','fixture')")
        connection.execute(f"PRAGMA application_id={APPLICATION_ID}")
        connection.execute("PRAGMA user_version=3")
    def fail(stage):
        if stage == "migration_before_commit":
            raise OSError("interrupted upgrade")
    with pytest.raises(OSError):
        Library(root, fault=fail)
    with sqlite3.connect(root / "library.sqlite") as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 3
        assert not connection.execute("SELECT 1 FROM sqlite_master WHERE name='multicam_projects'").fetchall()
        assert connection.execute("SELECT value_json FROM settings WHERE key='keep-me'").fetchone()[0] == "42"
    assert list((root / "backups").glob("*/library.sqlite"))
    upgraded = Library(root)
    try:
        assert upgraded.connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert upgraded._setting("keep-me") == 42
    finally:
        upgraded.close()


@pytest.mark.media
def test_undo_after_restart_uses_only_the_selected_projects_cuts(authored_media, tmp_path):
    from freestyle_video_player.adapters.library import Library

    root = tmp_path / "Library"
    value = real_project(authored_media, tmp_path)
    repository = Library(root)
    try:
        first = repository.save_multicam_project(value)
        other = repository.save_multicam_project(value)
        cut = repository.create_multicam_cut(first["id"], first, [0, 1], [1, 1])
        second = repository.create_multicam_cut(other["id"], other, [0, 1], [1, 1])
        for item, name in ((cut, "Первый"), (second, "Другой")):
            note = repository.note_for_clip(item["clip"]["id"])
            repository.edit_note(note["id"], note["revision"], name, {"athlete": name, "trick": "Loop"})
        repository.delete_multicam_cut(cut["id"])
    finally:
        repository.close()

    reopened = Library(root)
    try:
        restored, = reopened.undo_multicam_action(first["id"])["cuts"]
        assert restored["clip"]["note"]["edited_text"] == "Первый"
        reverted, = reopened.undo_multicam_action(first["id"])["cuts"]
        assert reverted["id"] == cut["id"] and not reverted["clip"]["note"]["edited_text"]
        assert reopened.undo_multicam_action(first["id"])["cuts"] == []
        untouched, = reopened.multicam_project(other["id"])["cuts"]
        assert untouched["id"] == second["id"] and untouched["clip"]["note"]["edited_text"] == "Другой"
    finally:
        reopened.close()


@pytest.mark.media
def test_retime_moves_both_cameras_keeps_note_and_undo_restores_range(authored_media, tmp_path):
    from freestyle_video_player.adapters.library import Library

    root = tmp_path / "Library"
    value = real_project(authored_media, tmp_path)
    repository = Library(root)
    try:
        saved = repository.save_multicam_project(value)
        duration = F(*value["tracks"][0]["parts"][0]["duration"])
        cut = repository.create_multicam_cut(saved["id"], saved, [0, 1], [1, 1])
        note = repository.note_for_clip(cut["clip"]["id"])
        repository.edit_note(note["id"], note["revision"], "Иван, луп", {"athlete": "Иван", "trick": "Loop"})
        # The new range crosses into the second recording of each camera.
        begin, end = duration - F(1, 2), duration + F(1, 2)
        moved, = repository.retime_multicam_cut(cut["id"], begin, end)["cuts"]
        assert (moved["begin"], moved["end"]) == ([begin.numerator, begin.denominator], [end.numerator, end.denominator])
        assert [len(camera) for camera in moved["spans"]] == [2, 2]
        assert moved["clip"]["current_revision"] == 2 and moved["clip"]["note"]["edited_text"] == "Иван, луп"
        plans = repository.prepare_multicam_export([cut["id"]], tmp_path / "exports")
        assert len(plans) == 2
        with pytest.raises(ValueError):
            repository.retime_multicam_cut(cut["id"], [2, 1], [1, 1])
    finally:
        repository.close()

    reopened = Library(root)
    try:
        restored, = reopened.undo_multicam_action(saved["id"])["cuts"]
        assert (restored["begin"], restored["end"]) == ([0, 1], [1, 1]) and restored["clip"]["current_revision"] == 1
        assert [len(camera) for camera in restored["spans"]] == [1, 1]
        # A second change after undo gets a fresh revision number.
        again, = reopened.retime_multicam_cut(cut["id"], [1, 2], [1, 1])["cuts"]
        assert again["clip"]["current_revision"] == 3
        reopened.delete_multicam_cut(cut["id"])
        with pytest.raises(ValueError, match="удалён"):
            reopened.retime_multicam_cut(cut["id"], [0, 1], [1, 1])
    finally:
        reopened.close()


@pytest.mark.media
def test_fragment_where_one_camera_was_not_recording_keeps_the_other(authored_media, tmp_path):
    from freestyle_video_player.adapters.library import Library
    from freestyle_video_player.adapters.export import export_clip
    value = real_project(authored_media, tmp_path)
    value["offset"] = [4, 1]  # camera 2 starts 4 s later and ends 4 s later
    repository = Library(tmp_path / "Library")
    try:
        saved = repository.save_multicam_project(value)
        total = sum(F(*part["duration"]) for part in value["tracks"][0]["parts"])
        first = repository.create_multicam_cut(saved["id"], saved, F(1, 2), F(3, 2))
        assert first["spans"][0] and first["spans"][1] == []
        second = repository.create_multicam_cut(saved["id"], saved, total + 3, total + F(7, 2))
        assert second["spans"][0] == [] and second["spans"][1]
        for cut, camera in ((first, 0), (second, 1)):
            note = repository.note_for_clip(cut["clip"]["id"])
            repository.edit_note(note["id"], note["revision"], "Луп", {"trick": "Loop"})
            plan, = repository.prepare_multicam_export([cut["id"]], tmp_path / "exports")
            assert plan["pair"]["camera"] == camera and plan["pair"]["cameras"] == 1
            result = export_clip(plan)
            assert "_cam" not in Path(result["video_path"]).name
        retimed = repository.retime_multicam_cut(first["id"], [1, 4], [5, 4])
        assert next(cut for cut in retimed["cuts"] if cut["id"] == first["id"])["spans"][1] == []
    finally:
        repository.close()


@pytest.mark.media
def test_paired_export_decodes_again_when_the_packets_were_wrong(authored_media, tmp_path, monkeypatch):
    from freestyle_video_player.adapters import export
    from freestyle_video_player.adapters.library import Library
    value = real_project(authored_media, tmp_path)
    repository = Library(tmp_path / "Library")
    try:
        saved = repository.save_multicam_project(value)
        duration = F(*value["tracks"][0]["parts"][0]["duration"])
        cut = repository.create_multicam_cut(saved["id"], saved, duration - F(1, 2), duration + F(1, 2))
        note = repository.note_for_clip(cut["clip"]["id"])
        repository.edit_note(note["id"], note["revision"], "Иван, луп", {"athlete": "Иван", "trick": "Loop"})
        plan = repository.prepare_multicam_export([cut["id"]], tmp_path / "exports")[0]
        original, calls = export.resolve_window, []

        def lying(plan, checkpoint, fast=True):
            calls.append(fast)
            resolved = original(plan, checkpoint, fast)
            if fast and len(resolved["pts"]) > 2:
                del resolved["pts"][len(resolved["pts"]) // 2]
            return resolved
        monkeypatch.setattr(export, "resolve_window", lying)
        result = export.export_clip(plan)
        assert False in calls and calls[0] is True
        frames = json.loads((Path(result["metadata_path"]).parent / next(
            name for name in json.loads(Path(result["metadata_path"]).read_text(encoding="utf-8"))["files"]
            if name.endswith(".frames.json"))).read_text(encoding="utf-8"))
        assert all("fast" not in part["resolved"] for part in frames["parts"])
    finally:
        repository.close()
