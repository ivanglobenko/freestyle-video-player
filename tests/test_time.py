from fractions import Fraction as F

import pytest

from freestyle_video_player.domain.time import IndexedFrame, MediaTime, PresentationIndex


def timeline(pts, end=None):
    occurrences = {}
    frames = []
    for ordinal, value in enumerate(pts):
        occurrence = occurrences.get(value, 0)
        frames.append(IndexedFrame(ordinal, MediaTime(value, 1, 1000), occurrence))
        occurrences[value] = occurrence + 1
    return PresentationIndex(tuple(frames), MediaTime(end, 1, 1000) if end is not None else None)


def test_vfr_uses_explicit_presentation_frames_and_exclusive_out():
    index = timeline([0, 40, 100, 116], 200)
    selected = index.inclusive_range(1, 2)
    assert (selected.start_ordinal, selected.end_ordinal) == (1, 3)
    assert (selected.start, selected.end) == (F(40, 1000), F(116, 1000))
    assert index.at_or_after(F(70, 1000)).ordinal == 2
    assert index.at_or_before(F(70, 1000)).ordinal == 1
    assert index.at_or_after(F(201, 1000)) is None


def test_repeated_pts_are_distinct_frames_and_need_occurrences():
    index = timeline([0, 40, 40, 116], 200)
    assert index.step(1, 1).ordinal == 2
    assert index.step(2, -1).ordinal == 1
    assert index.frames[2].pts_occurrence == 1
    with pytest.raises(ValueError, match="ambiguous"):
        index.inclusive_range(1, 1)


def test_retro_anchors_at_end_of_current_frame_and_clamps_to_first():
    index = timeline([0, 40, 100, 116], 200)
    assert index.retrospective(2, F(60, 1000)).start_ordinal == 2
    assert index.retrospective(3, F(30)).start_ordinal == 0
    assert index.retrospective(3, F(1, 1000)).start_ordinal == 3


def test_eof_is_never_guessed_from_average_rate():
    index = timeline([0, 40])
    with pytest.raises(ValueError, match="duration"):
        index.inclusive_range(0, 1)
    assert index.inclusive_range(0, 0).end == F(40, 1000)


def test_discontinuity_requires_another_epoch():
    with pytest.raises(ValueError, match="epoch"):
        timeline([900, 950, 0, 50])


@pytest.mark.parametrize("ticks, floor, ceil", [(1001, 16, 17), (-1001, -17, -16)])
def test_5994_ticks_and_signed_rounding(ticks, floor, ceil):
    time = MediaTime(ticks, 1, 60000)
    assert time.rescale(F(1, 1000), "floor").ticks == floor
    assert time.rescale(F(1, 1000), "ceil").ticks == ceil
    with pytest.raises(ValueError, match="precision"):
        time.rescale(F(1, 1000))
    assert time.rescale(F(1, 120000)).ticks == ticks * 2


def test_bad_range_and_zero_bases_are_refused():
    with pytest.raises(ValueError):
        MediaTime(0, 1, 0)
    with pytest.raises(TypeError):
        MediaTime(0.2, 1, 1000)
    with pytest.raises(ValueError):
        timeline([0, 40], 80).inclusive_range(1, 0)
