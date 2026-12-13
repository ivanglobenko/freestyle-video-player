"""A single recording is a session with one camera track."""

from fractions import Fraction as F
import json
from pathlib import Path
import shutil

import av
import pytest

from conftest import FakePlayer
from test_multicam import recording
from test_multicam_ui import settle
from freestyle_video_player.application.multicam import MulticamController
from freestyle_video_player.application.player import PlayerController
from freestyle_video_player.domain.multicam import (automatic_offset, bounds, camera_count, cut_spans, locate,
    track_from_recordings, validate_project)


def single():
    tracks = [track_from_recordings([recording("a1"), recording("a2", date=103)])]
    return validate_project({"tracks": tracks, "offset": [7, 1], "primary": 0, "secondary_visible": True})


def test_one_track_session_has_no_offset_second_view_or_second_camera():
    project = single()
    assert camera_count(project) == 1
    assert project["offset"] == [0, 1] and project["secondary_visible"] is False
    assert project["name"] == "a1"
    assert bounds(project) == (F(0), F(6))
    assert locate(project, 0, F(4)) == (1, F(1)) and locate(project, 1, F(4)) is None
    assert automatic_offset(project["tracks"]) == [0, 1]
    spans = cut_spans(project, F(2), F(4))
    assert len(spans) == 1 and [span["part"]["path"] for span in spans[0]] == ["/a1", "/a2"]


def test_session_rejects_missing_or_extra_cameras_and_wrong_primary():
    track = track_from_recordings([recording("a1")])
    for tracks in ([], [track, track, track]):
        with pytest.raises(ValueError):
            validate_project({"tracks": tracks})
    with pytest.raises(ValueError):
        validate_project({"tracks": [track], "primary": 1})


def test_controller_drives_only_the_single_camera():
    ports = [FakePlayer(), FakePlayer()]
    controller = MulticamController([PlayerController(port) for port in ports])
    controller.set_project(single(), at=1.)
    settle(controller, ports)
    assert controller.preview_cameras == (0,)
    assert controller.present == [True, False] and controller.indices[1] is None
    assert not any(call[0] == "command" and call[2][0] == "loadfile" for call in ports[1].calls)
    controller.play()
    controller.tick()
    assert controller.controllers[0].state.desired_playing
    assert not controller.controllers[1].state.desired_playing


@pytest.mark.media
def test_single_camera_cut_exports_one_file_without_camera_suffix(authored_media, tmp_path):
    from freestyle_video_player.adapters.export import export_clip
    from freestyle_video_player.adapters.library import Library
    from freestyle_video_player.workers.multicam import probe_recording
    path = tmp_path / "training.mkv"
    shutil.copyfile(authored_media / "cfr25_lossless.mkv", path)
    value = validate_project({"tracks": [track_from_recordings([probe_recording(path)])]})
    repository = Library(tmp_path / "Library")
    try:
        saved = repository.save_multicam_project(value)
        cut = repository.create_multicam_cut(saved["id"], saved, F(1, 2), F(3, 2))
        note = repository.note_for_clip(cut["clip"]["id"])
        repository.edit_note(note["id"], note["revision"], "Иван, луп", {"athlete": "Иван", "trick": "Loop"})
        plans = repository.prepare_multicam_export([cut["id"]], tmp_path / "exports")
        assert len(plans) == 1 and plans[0]["pair"]["cameras"] == 1
        result = export_clip(plans[0])
        assert "_cam" not in Path(result["video_path"]).name
        with av.open(result["video_path"]) as output:
            assert abs(float(output.duration / av.time_base) - 1) < .002
        manifest = json.loads(Path(result["metadata_path"]).read_text(encoding="utf-8"))
        assert manifest["verification"]["video_pts_verified"]
    finally:
        repository.close()


def test_frame_step_moves_common_clock_to_primary_frame_and_follower_matches():
    from test_multicam import project
    from freestyle_video_player.application.player import PlayerEvent
    now = [10.]
    ports = [FakePlayer(), FakePlayer()]
    controller = MulticamController([PlayerController(port) for port in ports], clock=lambda: now[0])
    controller.set_project(project(), at=2.)
    settle(controller, ports)
    primary, follower = controller.controllers
    assert controller.step(1)
    assert ("command", primary.state.generation, ("frame-step",)) in ports[0].calls
    assert not controller.playing
    now[0] += .05
    ports[0].events.append(PlayerEvent("property", primary.state.generation, ("time-pos", 2.04)))
    controller.tick()
    assert controller.position == pytest.approx(2.04)
    settle(controller, ports)
    seeks = [call for call in ports[1].calls if call[0] == "command" and call[2][0] == "seek"]
    assert float(seeks[-1][2][1]) == pytest.approx(1.04)
    assert controller.position == pytest.approx(2.04)
    controller.seek(1.)
    assert controller._stepping is None


@pytest.mark.media
def test_opening_a_recording_reuses_its_session_and_adopts_earlier_clips(library, authored_media):
    from test_library import point
    from freestyle_video_player.workers.multicam import probe_recording
    repository, snapshot, metadata = library
    repository.mark_in("open-1", point(F(1)))
    manual = repository.create_clip("open-1", point(F(2)))["clips"][0]
    retro = repository.create_clip("open-1", point(F(3)), duration=[1, 2])["clips"][0]
    listing = repository.multicam_projects()
    assert listing["items"] == [] and listing["legacy"][0]["clips"] == 2
    recording = probe_recording(authored_media / "vfr_lossless.mkv")
    opened = repository.open_single_camera(recording)
    assert len(opened["tracks"]) == 1 and opened["name"] == "vfr_lossless.mkv"
    from freestyle_video_player.domain.clips import FrameRef
    from freestyle_video_player.adapters.multicam_export import resolve_multicam
    for clip in (manual, retro):
        cut = next(c for c in opened["cuts"] if c["clip"]["id"] == clip["id"])
        saved = clip["bounds"]
        assert F(*cut["begin"]) == FrameRef(**saved["start"]).time - F(*recording["origin"])
        assert F(*cut["end"]) == F(*saved["end_time"]) - F(*recording["origin"])
        resolved = resolve_multicam({"spans": cut["spans"][0], "pair": cut}, lambda: None)
        pts = resolved["parts"][0]["pts"]
        assert (pts[0], pts[-1], len(pts)) == (
            saved["start"]["pts"], saved["last"]["pts"], saved["end_ordinal"] - saved["start"]["display_ordinal"])
    assert all(len(cut["spans"]) == 1 and cut["clip"]["id"] for cut in opened["cuts"])
    again = repository.open_single_camera(recording)
    assert again["id"] == opened["id"] and len(again["cuts"]) == 2
    listing = repository.multicam_projects()
    assert [item["id"] for item in listing["items"]] == [opened["id"]]
    assert listing["legacy"] == [] and listing["last"] == opened["id"]
    note = repository.note_for_clip(opened["cuts"][0]["clip"]["id"])
    repository.edit_note(note["id"], note["revision"], "Иван, луп", {"athlete": "Иван", "trick": "Loop"})
    plans = repository.prepare_multicam_export([opened["cuts"][0]["id"]], authored_media.parent / "exports")
    assert len(plans) == 1 and plans[0]["pair"]["cameras"] == 1


@pytest.mark.media
def test_one_frame_legacy_clip_keeps_its_frame_after_upgrade(library, authored_media):
    from test_library import create
    from freestyle_video_player.adapters.multicam_export import resolve_multicam
    from freestyle_video_player.workers.multicam import probe_recording

    repository, _, _ = library
    clip = create(repository, 0, 0)["clips"][0]
    opened = repository.open_single_camera(probe_recording(authored_media / "vfr_lossless.mkv"))
    cut, = opened["cuts"]
    assert cut["clip"]["id"] == clip["id"]
    assert cut["begin"] == [0, 1] and cut["end"] == clip["bounds"]["end_time"]

    # Simulate the span format written by the previous 0.9 build.
    span, = cut["spans"][0]
    del span["bounds"]
    span["end"] = [1, 10]
    repository.connection.execute("UPDATE multicam_cuts SET spans_json=?,end_json=? WHERE id=?",
                                 (json.dumps([[span]]), json.dumps(span["end"]), cut["id"]))
    restored = repository.multicam_cut(cut["id"])
    assert restored["end"] == clip["bounds"]["end_time"]
    resolved = resolve_multicam({"spans": restored["spans"][0], "pair": restored}, lambda: None)
    assert resolved["parts"][0]["pts"] == [clip["bounds"]["start"]["pts"]]


@pytest.mark.media
def test_repeated_relink_restores_project_and_historical_cut_after_restart(library, tmp_path):
    from freestyle_video_player.adapters.files import file_sha, identify
    from freestyle_video_player.adapters.library import Library
    from freestyle_video_player.workers.multicam import probe_recording

    repository, snapshot, _ = library
    source = snapshot["source"]
    first = Path(source["path"])
    project = repository.open_single_camera(probe_recording(first))
    cut = repository.create_multicam_cut(project["id"], project, [1, 2], [3, 2])
    second = tmp_path / "copy.mkv"
    third = tmp_path / "renamed.mkv"
    shutil.copyfile(first, second)
    repository.relink_review_source(source["id"], str(second), identify(second), file_sha(second))
    repository.save_multicam_state(project["id"], {"position": [1, 1]})
    second.rename(third)
    repository.relink_review_source(source["id"], str(third), identify(third), file_sha(third))
    root = repository.root
    repository.close()
    reopened = Library(root)
    try:
        restored = reopened.open_single_camera(probe_recording(third))
        assert restored["id"] == project["id"] and restored["position"] == [1, 1]
        assert restored["cuts"][0]["id"] == cut["id"]
        assert restored["cuts"][0]["timeline"]["tracks"][0]["parts"][0]["path"] == str(third)
        assert restored["cuts"][0]["spans"][0][0]["source"]["id"] == source["id"]
        assert restored["cuts"][0]["spans"][0][0]["source"]["path"] == str(third)
    finally:
        reopened.close()
