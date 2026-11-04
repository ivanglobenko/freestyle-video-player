from fractions import Fraction
import hashlib
import json
import random

from PIL import Image
import pytest

from freestyle_video_player.adapters.files import identify, SourceChanged
from freestyle_video_player.adapters.frame_index import BinaryIndex
from freestyle_video_player.adapters.media import Cancelled, index_source, preview


def test_production_previews_match_all_authored_pictures_and_pts(authored_media, tmp_path):
    from verify_frame_oracle import read_picture_id

    oracle = json.loads((authored_media / "oracle.json").read_text())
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
    assert not any(json.loads(path.read_text()).get("complete") for path in tmp_path.glob("*.json"))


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
