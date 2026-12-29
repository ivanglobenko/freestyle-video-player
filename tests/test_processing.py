from fractions import Fraction
import json
from pathlib import Path

import av
import pytest

from freestyle_video_player.adapters.export import export_clip
from freestyle_video_player.domain.clips import rational
from freestyle_video_player.domain.processing import activity_intervals, next_activity, path_component
from verify_frame_oracle import read_picture_id


def make_export(repository, observed_in=Fraction(3, 5), observed_out=Fraction(2), origin=(0, 1)):
    repository.mark_in("open-1", {"at": [observed_in.numerator, observed_in.denominator], "origin": origin})
    clip = repository.create_clip("open-1", {"at": [observed_out.numerator, observed_out.denominator], "origin": origin})["committed_clip_id"]
    note = repository.note_for_clip(clip)
    repository.edit_note(note["id"], note["revision"], "Иван, панам", {"athlete": "Иван", "trick": "Pan Am"})
    return clip


def test_export_saves_under_athlete_element_and_verifies_vfr_picture_ids(library, tmp_path):
    repository, _, _ = library
    clip = make_export(repository)
    plan = repository.prepare_export("open-1", [clip], tmp_path / "Выбранная папка")[0]
    progress = []
    result = export_clip(plan, emit=lambda phase, value: progress.append((phase, value)))
    assert progress[0] == ("resolving", None) and progress[-1] == ("publishing", None)
    for phase in ("encoding", "verifying"):
        values = [value for stage, value in progress if stage == phase]
        assert values[0] == 0 and values[-1] == 1 and values == sorted(values)
    video = Path(result["video_path"])
    assert video.parent == tmp_path / "Выбранная папка" / "Иван" / "Pan Am"
    with av.open(str(video)) as container:
        ids = [read_picture_id(frame.to_image()) for frame in container.decode(video=0)]
    assert ids == list(range(4, 21))
    manifest = json.loads(Path(result["metadata_path"]).read_text(encoding="utf-8"))
    assert Path(result['metadata_path']).parent == tmp_path / 'Выбранная папка' / '.freestyle/assets/exports' / plan['id']
    assert manifest['schema_version'] == 2
    assert (Path(result['metadata_path']).parent / manifest['video']).resolve() == video
    assert all(path.suffix == '.mp4' for path in video.parent.iterdir())
    assert manifest["note"]["fields"]["athlete"] == "Иван"
    assert manifest["verification"]["video_pts_verified"]
    assert result["verification"]["video_frames"] == 17
    # A retry gets its own filename; the existing video stays byte-identical.
    original = video.read_bytes()
    second = export_clip(repository.prepare_export("open-1", [clip], tmp_path / "Выбранная папка")[0])
    assert second["video_path"] != result["video_path"] and video.read_bytes() == original


def test_cancelled_export_never_reports_verified_or_changes_source(library, tmp_path):
    repository, snapshot, _ = library
    clip = make_export(repository)
    plan = repository.prepare_export("open-1", [clip], tmp_path / "exports")[0]
    original = Path(snapshot["source"]["path"]).read_bytes()
    def cancel():
        raise InterruptedError("cancelled")
    with pytest.raises(InterruptedError):
        export_clip(plan, cancel)
    assert Path(snapshot["source"]["path"]).read_bytes() == original


def test_activity_never_skips_unknown_or_outside_analysis_coverage():
    config = {"sample_hz": 2, "before": 0, "after": 0, "merge_gap": 0}
    observations = [{"time": i / 2, "score": (0.9 if i in (8, 9) else 0.0)} for i in range(14)]
    intervals = activity_intervals(observations, config, 0, 6.5)
    assert next_activity(intervals, 1, 0, 6.5) == 3.5
    assert next_activity(intervals, 4, 0, 6.5) is None
    assert next_activity(intervals, 7, 0, 6.5) is None
    observations[2]["score"] = None
    unknown = activity_intervals(observations, config, 0, 6.5)
    assert next_activity(unknown, 1, 0, 6.5) is None


@pytest.mark.parametrize("value,expected", [("../Иван", "_Иван"), ("CON", "_CON"), ("  Анна. ", "Анна")])
def test_export_folder_names_are_safe_on_windows(value, expected):
    assert path_component(value) == expected


@pytest.mark.parametrize("name", ["vfr_lossless.mkv", "offset_lossless.mkv", "cfr60_bframes.mp4"])
def test_export_resolves_observed_times_without_a_full_frame_index(authored_media, tmp_path, name):
    from freestyle_video_player.adapters.library import Library
    from freestyle_video_player.adapters.export import file_sha
    repository = Library(tmp_path / "Library")
    source = authored_media / name
    before = file_sha(source)
    try:
        snapshot = repository.bind_source(source, "open-1")
        clip = make_export(repository, Fraction(1, 2), Fraction(1), origin=None)
        assert repository._clip(clip)["bounds"] is None
        plan = repository.prepare_export("open-1", [clip], tmp_path / "exports")[0]
        result = export_clip(plan)
        metadata = json.loads(Path(result["metadata_path"]).read_text(encoding="utf-8"))
        start, end = map(lambda key: Fraction(*metadata["resolved"][key]), ("start", "end"))
        with av.open(str(source)) as container:
            origin = Fraction(container.start_time or 0, av.time_base)
            expected = [read_picture_id(f.to_image()) for f in container.decode(video=0)
                        if start <= f.pts * f.time_base < end]
        assert start - origin <= Fraction(1, 2)
        with av.open(result["video_path"]) as container:
            assert [read_picture_id(f.to_image()) for f in container.decode(video=0)] == expected
        assert file_sha(source) == before == file_sha(snapshot["source"]["path"])
        assert not list((repository.root / "cache/frame-index").glob("*"))
    finally:
        repository.close()


def test_export_carries_original_note_audio_and_dictionary(library, tmp_path):
    from test_notes import audio
    from freestyle_video_player.adapters.export import file_sha
    repository, _, _ = library
    clip = make_export(repository)
    note, _ = audio(repository, clip)
    note = repository.finish_note(note["id"])
    result = export_clip(repository.prepare_export("open-1", [clip], tmp_path / "exports")[0])
    metadata = json.loads(Path(result["metadata_path"]).read_text(encoding="utf-8"))
    audio_name = next(name for name in metadata["files"] if name.endswith(".note.wav"))
    assert file_sha(Path(result["metadata_path"]).parent / audio_name) == note["audio_sha256"]
    assert metadata["dictionary"] == repository.dictionary()
    assert all(file_sha(Path(result["metadata_path"]).parent / name) == digest for name, digest in metadata["files"].items())
    assert all(path.suffix == '.mp4' for path in Path(result['video_path']).parent.iterdir())


def test_analysis_cache_is_bound_to_roi_model_and_start_and_recovery_keeps_coverage(library):
    from freestyle_video_player.adapters.library import Library
    repository, _, _ = library
    config = {"before": 0, "after": 0, "merge_gap": 0}
    run = repository.start_analysis("open-1", config, "a" * 64)
    samples = [{"time": n / 2, "score": .8 if n == 5 else 0} for n in range(8)]
    done = repository.analysis_chunk(run["id"], samples, 3.5, "complete")
    cached = repository.start_analysis("open-1", config, "a" * 64)
    assert cached["cache_hit"] and cached["intervals"] == done["intervals"]
    for changed, model, start in (({"roi": [0, 0, .5, .5]}, "a" * 64, 0), ({}, "b" * 64, 0), ({}, "a" * 64, 1)):
        assert not repository.start_analysis("open-1", {**config, **changed}, model, start)["cache_hit"]
    partial = repository.start_analysis("open-1", config, "c" * 64)
    repository.analysis_chunk(partial["id"], samples[:4], 1.5)
    clip = make_export(repository)
    plan = repository.prepare_export("open-1", [clip], repository.root / "exports")[0]
    root = repository.root
    repository.close()
    reopened = Library(root)
    try:
        recovered = reopened.analysis_view(partial["id"])
        assert recovered["state"] == "interrupted" and recovered["sample_count"] == 4
        assert recovered["covered_until"] == 1.5
        assert reopened.clip_exports(clip)[0]["state"] == "interrupted"
        assert reopened.clip_exports(clip)[0]["id"] == plan["id"]
    finally:
        reopened.close()


def test_invalid_analysis_chunk_does_not_publish_coverage(library):
    repository, _, _ = library
    run = repository.start_analysis("open-1", {}, "a" * 64)
    with pytest.raises(ValueError):
        repository.analysis_chunk(run["id"], [{"time": .5, "score": 0}, {"time": .2, "score": 1}], 1)
    view = repository.analysis_view(run["id"])
    assert view["covered_until"] == 0 and view["sample_count"] == 0


def test_analysis_distinguishes_real_hits_from_unknown_coverage_and_rejects_old_policy_cache(library):
    import hashlib
    from freestyle_video_player.adapters.processing_repository import pack
    repository, _, _ = library
    run = repository.start_analysis("open-1", {}, "a" * 64)
    done = repository.analysis_chunk(run["id"], [
        {"time": 0, "score": .0}, {"time": .5, "score": None},
        {"time": 1, "score": .8}, {"time": 1.5, "score": .0}], 1.5, "complete")
    assert done["positive_count"] == 1 and done["unknown_count"] == 1
    assert done["first_positive"] == 1 and done["unknown_intervals"]
    assert repository.start_analysis("open-1", {}, "a" * 64)["cache_hit"]
    legacy_key = hashlib.sha256(pack({"source": run["source"]["signature"], "config": run["config"],
                                     "model": "a" * 64, "policy": 1, "start": round(run["start"], 3)}).encode()).hexdigest()
    repository.connection.execute("UPDATE activity_runs SET cache_key=? WHERE id=?", (legacy_key, run["id"]))
    assert not repository.start_analysis("open-1", {}, "a" * 64)["cache_hit"]


def test_analysis_gaps_remain_active_and_sampling_uses_real_offset_pts(authored_media):
    from freestyle_video_player.adapters.detection import analyze
    from freestyle_video_player.adapters.files import identify
    source = authored_media / "offset_lossless.mkv"
    class Detector:
        def score(self, image, roi):
            return .0
    chunks = []
    analyze({"path": str(source), "identity": identify(source)}, "unused", {}, .3, lambda: None,
            lambda samples, until, state: chunks.append((samples, until, state)), Detector())
    assert chunks[-1][2] == "complete"
    observations = [s for samples, _, _ in chunks for s in samples]
    assert abs(observations[0]["time"] - .32) < .001
    assert all(s["time"] < 2 for s in observations)
    intervals = activity_intervals([{"time": 0, "score": 0}, {"time": 4, "score": 0}, {"time": 5, "score": .9}],
                                   {"before": 0, "after": 0, "merge_gap": 0}, 0, 5)
    assert next_activity(intervals, 1, 0, 5) is None


def test_cancel_pending_export_preparation_and_late_model_cannot_start_tasks(tmp_path):
    import threading
    from freestyle_video_player.application.processing import ProcessingCoordinator
    class Clips:
        root, token = tmp_path, "current"
        def __init__(self):
            self.calls = []
        def external(self, op, *args):
            self.calls.append((op, args))
            return str(len(self.calls))
    class Worker:
        cancel = threading.Event()
        def poll(self):
            return [{"kind": "model", "id": "model", "result": {"sha256": "a" * 64}}]
    clips = Clips()
    coordinator = ProcessingCoordinator(clips)
    coordinator.export(["clip"], tmp_path)
    request = next(key for key, purpose in coordinator.requests.items() if purpose == 'exports')
    coordinator.worker = Worker()
    coordinator.active = {"op": "model", "id": "model", "token": "current", "epoch": 0}
    coordinator.cancel()
    coordinator.consume({"kind": "repository", "id": request, "context": "current", "result": [{"id": "export"}]})
    coordinator.poll()
    assert not coordinator.queue and not coordinator.active
    assert [op for op, _ in clips.calls] == ['exports_to_organize', "prepare_export", "export_result"]
    assert clips.calls[-1][1] == ("export", "cancelled")


def test_v2_upgrade_rolls_back_processing_ddl_and_preserves_backup(tmp_path):
    import hashlib
    from importlib.resources import files
    import sqlite3
    from freestyle_video_player.adapters.library import Library, APPLICATION_ID
    root = tmp_path / "Library"
    root.mkdir()
    connection = sqlite3.connect(root / "library.sqlite")
    for number, name in ((1, "0001_core"), (2, "0002_notes")):
        script = files("freestyle_video_player.adapters").joinpath(f"migrations/{name}.sql").read_text(encoding="utf-8")
        connection.executescript(script)
        connection.execute("INSERT INTO schema_migrations VALUES(?,?,?,?,?)", (number, name, hashlib.sha256(script.encode()).hexdigest(), "fixture", "fixture"))
    connection.execute(f"PRAGMA application_id={APPLICATION_ID}")
    connection.execute("PRAGMA user_version=2")
    connection.commit()
    connection.close()
    def fail(stage):
        if stage == "migration_before_commit":
            raise OSError("interrupted")
    with pytest.raises(OSError):
        Library(root, fault=fail)
    with sqlite3.connect(root / "library.sqlite") as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2
        assert not connection.execute("SELECT 1 FROM sqlite_master WHERE name='export_jobs'").fetchall()
    backups = list((root / "backups").glob("*/library.sqlite"))
    assert backups
    with sqlite3.connect(backups[0]) as backup:
        assert backup.execute("PRAGMA user_version").fetchone()[0] == 2
    upgraded = Library(root)
    try:
        from freestyle_video_player.adapters.library import SCHEMA_VERSION
        assert upgraded.connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    finally:
        upgraded.close()


@pytest.mark.media
def test_export_preserves_source_audio_timing_with_nonzero_origin(tmp_path):
    import numpy as np
    from frame_oracle import picture
    from freestyle_video_player.adapters.library import Library
    source = tmp_path / "audio-offset.mkv"
    rate = 48000
    with av.open(str(source), "w") as container:
        video = container.add_stream("ffv1", rate=25)
        video.width, video.height, video.pix_fmt = 320, 180, "bgr0"
        video.time_base = video.codec_context.time_base = Fraction(1, 1000)
        audio = container.add_stream("pcm_s16le", rate=rate)
        audio.layout = "mono"
        for n in range(50):
            frame = av.VideoFrame.from_image(picture(n))
            frame.pts, frame.time_base = 15000 + n * 40, Fraction(1, 1000)
            for packet in video.encode(frame):
                container.mux(packet)
            pts = 15 * rate + 6000 + n * 1920
            times = (np.arange(1920) + pts) / rate
            values = (np.sin(2 * np.pi * 440 * times) * 12000).astype(np.int16)[None]
            sound = av.AudioFrame.from_ndarray(values, format="s16", layout="mono")
            sound.pts, sound.time_base, sound.sample_rate = pts, Fraction(1, rate), rate
            for packet in audio.encode(sound):
                container.mux(packet)
        for stream in (video, audio):
            for packet in stream.encode():
                container.mux(packet)
    repository = Library(tmp_path / "Library")
    try:
        repository.bind_source(source, "open-1")
        clip = make_export(repository, Fraction(2, 5), Fraction(9, 10), origin=None)
        result = export_clip(repository.prepare_export("open-1", [clip], tmp_path / "exports")[0])
        manifest = json.loads(Path(result["metadata_path"]).read_text(encoding="utf-8"))
        assert manifest["verification"]["audio_input"]["samples"] == 24960
        start = float(Fraction(*manifest["resolved"]["start"]))
        decoded, expected = [], []
        with av.open(result["video_path"]) as container:
            for frame in container.decode(audio=0):
                values = frame.to_ndarray()[0]
                t = float(frame.pts * frame.time_base) + np.arange(frame.samples) / rate
                mask = (t > .04) & (t < .48)
                decoded.extend(values[mask])
                expected.extend(np.sin(2 * np.pi * 440 * (start + t[mask])))
        assert np.corrcoef(decoded, expected)[0, 1] > .98
    finally:
        repository.close()


def test_analysis_decodes_keyframes_only_when_they_fit_the_step(authored_media):
    from freestyle_video_player.adapters.detection import decoder_threads, keyframes_suffice
    source = str(authored_media / "offset_lossless.mkv")  # every frame is a keyframe
    assert keyframes_suffice(source, 0, 1.0)
    assert not keyframes_suffice(source, 0, 1e-4)
    assert 2 <= decoder_threads() <= 8


@pytest.mark.media
@pytest.mark.parametrize("name", ["cfr25_lossless.mkv", "vfr_lossless.mkv", "offset_lossless.mkv", "cfr60_bframes.mp4"])
def test_frame_times_from_packets_match_decoding(authored_media, name):
    """Boundaries come from the demuxed packets now; decoding the clip must give the same frames."""
    from freestyle_video_player.adapters.export import resolve_window
    from freestyle_video_player.adapters.files import identify
    path = authored_media / name
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        start = Fraction(stream.start_time or 0) * stream.time_base
        length = Fraction(stream.duration or 0) * stream.time_base or Fraction(container.duration, av.time_base)
    for begin, end, kind in ((Fraction(3, 10), Fraction(9, 10), "manual"), (Fraction(0), Fraction(1, 2), "manual"),
                             (None, length - Fraction(1, 20), "retro")):
        observed = ({"kind": "manual", "in": rational(begin), "out": rational(end), "origin": rational(start)} if kind == "manual"
                    else {"kind": "retro", "duration": [1, 1], "out": rational(end), "origin": rational(start)})
        plan = {"source": {"path": str(path), "identity": identify(path)}, "clip": {"observed": observed, "bounds": None}}
        fast, slow = resolve_window(plan, lambda: None), resolve_window(plan, lambda: None, fast=False)
        assert fast.pop("fast") is True and "fast" not in slow
        assert fast == slow, (name, begin, end)


@pytest.mark.media
def test_export_decodes_again_when_the_packets_were_wrong(library, tmp_path, monkeypatch):
    from freestyle_video_player.adapters import export
    repository, _, _ = library
    clip = make_export(repository)
    plan = repository.prepare_export("open-1", [clip], tmp_path / "out")[0]
    original, calls = export.resolve_window, []

    def lying(plan, checkpoint, fast=True):
        calls.append(fast)
        resolved = original(plan, checkpoint, fast)
        if fast:
            del resolved["pts"][len(resolved["pts"]) // 2]  # a frame the packets did not show
        return resolved
    monkeypatch.setattr(export, "resolve_window", lying)
    result = export.export_clip(plan)
    assert calls == [True, False] and result["verification"]["video_frames"] == 17
    manifest = json.loads(Path(result["metadata_path"]).read_text(encoding="utf-8"))
    assert "fast" not in manifest["resolved"]


def test_packet_check_matches_a_full_decode_and_catches_a_missing_frame(library, tmp_path):
    from freestyle_video_player.adapters.export import verify_mp4
    repository, _, _ = library
    clip = make_export(repository)
    result = export_clip(repository.prepare_export("open-1", [clip], tmp_path / "exports")[0])
    manifest = json.loads(Path(result["metadata_path"]).read_text(encoding="utf-8"))
    frames = json.loads((Path(result["metadata_path"]).parent / manifest["assets"]["frame_times"]).read_text(encoding="utf-8"))
    resolved = {**manifest["resolved"], "pts": frames["pts"]}
    video = result["video_path"]
    with av.open(video) as container:
        decoded = [frame.pts * frame.time_base for frame in container.decode(video=0)]
    tick = Fraction(*resolved["time_base"])
    assert decoded == sorted(decoded)
    assert [round(value, 6) for value in decoded] == [round((pts - frames["pts"][0]) * tick, 6) for pts in frames["pts"]]
    assert verify_mp4(video, resolved, lambda: None)["video_frames"] == len(decoded)
    with pytest.raises(ValueError):
        verify_mp4(video, {**resolved, "pts": frames["pts"][:-1]}, lambda: None)


class _Frames:
    """Stands in for a PyAV container whose decoder hands out frames at the given times."""

    def __init__(self, times):
        from types import SimpleNamespace
        self.times, self.start_time = times, 0
        self.streams = SimpleNamespace(video=[SimpleNamespace(codec_context=SimpleNamespace(), time_base=Fraction(1, 1000),
                                                              sample_aspect_ratio=None)])

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def frames(self):
        from types import SimpleNamespace
        for t in self.times:
            yield SimpleNamespace(pts=round(t * 1000), time_base=Fraction(1, 1000)), False


def analyzed(monkeypatch, times):
    from freestyle_video_player.adapters import detection
    container = _Frames(times)
    monkeypatch.setattr(detection.av, "open", lambda path: container)
    monkeypatch.setattr(detection, "checked_video", lambda c, s: c.frames())
    monkeypatch.setattr(detection, "keyframes_suffice", lambda *args: True)
    monkeypatch.setattr(detection, "assert_identity", lambda *args: None)
    monkeypatch.setattr(detection, "display_image", lambda frame, stream: frame)
    chunks = []
    detector = type("Detector", (), {"score": lambda self, image, roi: 0.5})()
    detection.analyze({"path": "x.MTS", "identity": None}, None, {}, 0, lambda: None,
                      lambda samples, until, state: chunks.append((samples, until, state)), detector)
    return chunks


def test_a_keyframe_released_late_does_not_stop_the_analysis(monkeypatch):
    """AVCHD .MTS with keyframes only: the decoder gives the 0.54 s keyframe before the 0 s one."""
    times = [0.54, 0.0] + [0.48 * index + 0.54 for index in range(1, 30)]
    chunks = analyzed(monkeypatch, times)
    assert chunks[-1][2] == "complete" and chunks[-1][1] == pytest.approx(times[-1])
    samples = [sample["time"] for samples, _, _ in chunks for sample in samples]
    assert samples == sorted(samples) and 0.0 not in samples


def test_a_real_jump_back_in_time_still_stops_the_analysis(monkeypatch):
    with pytest.raises(ValueError, match="Разрыв времени"):
        analyzed(monkeypatch, [0.0, 2.0, 4.0, 6.0, 8.0, 1.0])
