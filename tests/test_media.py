from fractions import Fraction
import hashlib
import json
import random

from PIL import Image
import pytest

from freestyle_video_player.adapters.files import identify, SourceChanged
from freestyle_video_player.adapters.frame_index import BinaryIndex
from freestyle_video_player.adapters.media import Cancelled, index_source, preview, time_preview


def test_production_previews_match_all_authored_pictures_and_pts(authored_media, tmp_path):
    from verify_frame_oracle import read_picture_id

    oracle = json.loads((authored_media / "oracle.json").read_text(encoding="utf-8"))
    checked = 0
    for fixture in oracle["fixtures"]:
        path = authored_media / fixture["file_name"]
        metadata = list(index_source(path, identify(path), tmp_path / "index"))[-1]["metadata"]
        ordinals = list(range(len(fixture["frames"])))
        random.Random(42).shuffle(ordinals)
        with BinaryIndex(metadata) as index:
            assert index.count == len(ordinals)
            for ordinal in ordinals:
                expected = fixture["frames"][ordinal]
                assert index.record(ordinal)[0] * index.base == expected["pts"] * Fraction(*fixture["time_base"])
                png = preview(path, metadata, ordinal, tmp_path / "previews")
                with Image.open(png) as image:
                    assert read_picture_id(image) == expected["ordinal"]
                    if expected["rgb_sha256"]:
                        assert hashlib.sha256(image.tobytes()).hexdigest() == expected["rgb_sha256"]
                checked += 1
    assert checked == 300


def test_index_cache_validates_full_hash_and_preview_refuses_changed_source(authored_media, tmp_path):
    import shutil

    source = tmp_path / "copied.mkv"
    shutil.copyfile(authored_media / "vfr_lossless.mkv", source)
    identity = identify(source)
    first = list(index_source(source, identity, tmp_path / "index"))[-1]
    second = list(index_source(source, identity, tmp_path / "index", expected_sha=first["metadata"]["sha256"]))[-1]
    assert second["cache_hit"]
    with pytest.raises(SourceChanged):
        list(index_source(source, identity, tmp_path / "index", expected_sha="0" * 64))
    source.write_bytes(b"changed")
    with pytest.raises(SourceChanged):
        preview(source, first["metadata"], 0, tmp_path / "previews")


def test_cancelled_index_does_not_publish_complete_cache(authored_media, tmp_path):
    source = authored_media / "vfr_lossless.mkv"
    with pytest.raises(Cancelled):
        list(index_source(source, identify(source), tmp_path, cancel=lambda: True))
    assert not any(json.loads(path.read_text(encoding="utf-8")).get("complete") for path in tmp_path.glob("*.json"))


def test_partial_index_does_not_invent_unseen_frames(authored_media, tmp_path):
    source = authored_media / "vfr_lossless.mkv"
    generator = index_source(source, identify(source), tmp_path)
    next(generator)
    prefix = next(generator)["metadata"]
    try:
        assert prefix["frame_count"] == 1 and not prefix["complete"]
        with BinaryIndex(prefix) as index:
            with pytest.raises(ValueError):
                index.resolve("source", {"kind": "retro", "out": [100, 1], "origin": [0, 1], "duration": [20, 1]})
            with pytest.raises(ValueError):
                index.bounds("source", 0, 0)
    finally:
        generator.close()


def test_cache_key_keeps_separate_library_revisions_independent(authored_media, tmp_path):
    source = authored_media / "vfr_lossless.mkv"
    identity = identify(source)
    a = list(index_source(source, identity, tmp_path, source_revision_id="a"))[-1]["metadata"]
    b = list(index_source(source, identity, tmp_path, source_revision_id="b"))[-1]["metadata"]
    assert a["index_key"] != b["index_key"] and a["sha256"] == b["sha256"]


@pytest.mark.parametrize("name", ["vfr_lossless", "offset_lossless", "cfr60_bframes"])
def test_timestamp_thumbnail_needs_no_frame_index_and_seeks_locally(authored_media, tmp_path, monkeypatch, name):
    from freestyle_video_player.adapters import media
    from freestyle_video_player.domain.clips import rational
    from verify_frame_oracle import read_picture_id

    oracle = json.loads((authored_media / "oracle.json").read_text(encoding="utf-8"))
    fixture = next(item for item in oracle["fixtures"] if item["fixture_id"] == name)
    source = authored_media / fixture["file_name"]
    stats = {"decoded": 0, "seeks": 0}
    original_open = media.av.open

    class TrackedContainer:
        def __init__(self, *args, **kwargs):
            self.container = original_open(*args, **kwargs)

        def __getattr__(self, name):
            return getattr(self.container, name)

        def __enter__(self):
            self.container.__enter__()
            return self

        def __exit__(self, *args):
            return self.container.__exit__(*args)

        def seek(self, *args, **kwargs):
            stats["seeks"] += 1
            return self.container.seek(*args, **kwargs)

        def decode(self, *args, **kwargs):
            for frame in self.container.decode(*args, **kwargs):
                stats["decoded"] += 1
                yield frame

    monkeypatch.setattr(media.av, "open", TrackedContainer)
    iterator = index_source(source, identify(source), tmp_path / "index", prepare_index=False)
    metadata = next(iterator)["metadata"]
    assert stats["decoded"] == 0 and metadata["frame_count"] == 0
    assert metadata["sha256"] is None  # Preview is available before the full-file hash too.
    assert not list((tmp_path / "index").glob("*.bin"))
    # The target lies between authored PTS, including variable rate and nonzero origin.
    expected = fixture["frames"][-5]
    target = (expected["pts"] - Fraction(1, 2)) * Fraction(*fixture["time_base"])
    image = time_preview(source, metadata, rational(target), tmp_path / "previews")
    with Image.open(image) as picture:
        assert read_picture_id(picture) == expected["ordinal"]
    assert stats["seeks"] == 1
    assert stats["decoded"] < 24
    # A cached miniature requires no additional decoder work.
    before = dict(stats)
    assert time_preview(source, metadata, rational(target), tmp_path / "previews") == image
    assert stats == before
    messages = list(iterator)
    assert messages[-1]["metadata"]["sha256"] == fixture["sha256"]
    assert stats == before  # Verification reads bytes without decoding any frames.
