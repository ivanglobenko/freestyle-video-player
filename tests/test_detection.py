import numpy as np
import pytest

from freestyle_video_player.adapters.detection import presence_confidences


def test_presence_uses_the_winning_coco_class_and_ignores_mask_coefficients():
    raw = np.zeros((1, 116, 3), dtype=np.float32)
    raw[0, 4, 0] = .4  # person is only a secondary guess for this box
    raw[0, 4 + 2, 0] = .9  # winning class: car, not a target
    raw[0, 4 + 8, 1] = .3  # actual boat candidate
    raw[0, 4 + 37, 2] = .2
    raw[0, 84:, :] = 1000  # segmentation mask coefficients are not confidence
    scores = presence_confidences(raw)
    assert scores == pytest.approx({0: 0, 8: .3, 37: .2})
    assert max(scores.values()) == pytest.approx(.3)


def test_non_target_object_with_secondary_person_guess_is_not_activity():
    raw = np.zeros((1, 116, 1), dtype=np.float32)
    raw[0, 4, 0] = .8
    raw[0, 4 + 16, 0] = .9
    assert max(presence_confidences(raw).values()) == 0


def test_real_person_and_boat_presence_keep_their_highest_confidences():
    raw = np.zeros((1, 116, 4), dtype=np.float32)
    raw[0, 4, :2] = [.6, .85]
    raw[0, 4 + 8, 2] = .7
    raw[0, 4 + 37, 3] = .5
    assert presence_confidences(raw) == pytest.approx({0: .85, 8: .7, 37: .5})


@pytest.mark.parametrize("raw", [np.zeros((1, 83, 2)), np.zeros((2, 116, 2)), np.zeros((1, 116, 0))])
def test_unknown_output_shape_does_not_create_empty_coverage(raw):
    with pytest.raises(ValueError, match="формат"):
        presence_confidences(raw)


def test_non_finite_competing_class_does_not_turn_an_observation_into_empty_water():
    raw = np.zeros((1, 116, 1), dtype=np.float32)
    raw[0, 4 + 19, 0] = np.nan
    with pytest.raises(ValueError, match="неопределённую"):
        presence_confidences(raw)
