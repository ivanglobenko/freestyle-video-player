from fractions import Fraction
import json

import pytest

from freestyle_video_player.domain.time import IndexedFrame, MediaTime, PresentationIndex


@pytest.mark.media
def test_authored_pictures_pts_and_production_timeline(tmp_path):
    import av
    from frame_oracle import generate
    from verify_frame_oracle import verify

    manifest = generate(tmp_path / "oracle")
    report = verify(manifest)
    assert report["passed"]
    assert sum(row["verified_frames"] for row in report["fixtures"]) == 300
    oracle = json.loads(manifest.read_text(encoding="utf-8"))
    for fixture in oracle["fixtures"]:
        base = Fraction(*fixture["time_base"])
        with av.open(str(manifest.parent / fixture["file_name"])) as media:
            recovered = tuple(IndexedFrame(i, MediaTime(frame.pts, frame.time_base.numerator, frame.time_base.denominator))
                              for i, frame in enumerate(media.decode(video=0)))
        index = PresentationIndex(recovered, MediaTime(fixture["end_pts"], base.numerator, base.denominator))
        for expected in fixture["frames"]:
            selected = index.at_or_after(expected["pts"] * base)
            assert selected.ordinal == expected["ordinal"]
            assert index.step(selected.ordinal, 1).ordinal == min(selected.ordinal + 1, len(recovered) - 1)
        last = fixture["frames"][-1]["ordinal"]
        assert index.inclusive_range(last, last).end == fixture["end_pts"] * base
