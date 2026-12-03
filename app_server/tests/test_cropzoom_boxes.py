"""Training boxes (``cropzoom.anchor_boxes``) follow LP's inference rule for ``predict --detector``."""

from __future__ import annotations

import numpy as np
import pytest

from litpose_app.cropzoom import CropZoomConfig, anchor_boxes, low_confidence_warnings


def boxes(xy, conf, frame_hw=(100, 200), **box):
    cz = CropZoomConfig(detector="det", **(box or {"crop_ratio": 2.0}))
    return anchor_boxes(np.array(xy, dtype=float), np.array(conf, dtype=float), cz, lambda: frame_hw)


def test_anchors_below_the_threshold_are_left_out():
    xy = [[[10, 10], [20, 30], [500, 500]]]
    conf = [[0.9, 0.8, 0.1]]
    got, fallback = boxes(xy, conf, crop_ratio=2.0, detector_confidence_thresh=0.5)
    # centre (15, 20), side 2 * 20 = 40
    assert got.tolist() == [[-5, 0, 40, 40]]
    assert fallback == 0
    # Without a threshold every anchor counts, as before.
    got, _ = boxes(xy, conf, crop_ratio=2.0)
    assert got[0, 2] == 2 * 490


def test_a_frame_with_too_few_anchors_reuses_the_previous_box_or_the_full_frame():
    xy = [[[10, 10], [20, 30]], [[0, 0], [90, 90]], [[40, 40], [50, 50]], [[0, 0], [1, 1]]]
    conf = [[0.1, 0.9], [0.9, 0.9], [0.9, 0.9], [0.9, np.nan]]
    got, fallback = boxes(xy, conf, crop_ratio=2.0, detector_confidence_thresh=0.5)
    assert got.tolist() == [
        [0, 0, 100, 200],  # nothing yet: the full frame (h, w)
        [-45, -45, 180, 180],
        [35, 35, 20, 20],
        [35, 35, 20, 20],  # NaN confidence is not usable
    ]
    assert fallback == 2


def test_non_finite_anchors_are_left_out_and_fixed_size_is_rounded_up_to_even():
    got, fallback = boxes([[[10, 10], [np.nan, 5], [20, 20]]], [[0.9, 0.9, 0.9]], crop_size=31)
    assert got.tolist() == [[-1, -1, 32, 32]]
    assert fallback == 0


def test_low_confidence_warning_names_only_the_anchors():
    conf = {"nose": 0.95, "tailtip": 0.0, "tailbase": 0.05}
    assert [w.split(" for anchor keypoint ")[1].split()[0] for w in low_confidence_warnings(conf, [], "det")] == [
        "tailtip", "tailbase",
    ]
    assert low_confidence_warnings(conf, ["nose", "tailbase"], "det")[0].startswith(
        "Detector 'det' has mean confidence 0.05 for anchor keypoint tailbase"
    )


@pytest.mark.parametrize("thresh", [0.0, 0.5])
@pytest.mark.parametrize("box", [{"crop_ratio": 2.0}, {"crop_ratio": 3.3}, {"crop_size": 255}])
def test_training_boxes_match_lp_inference_boxes(thresh, box):
    """Same detector predictions -> same boxes as LP's KeypointBboxStage (needs LP and torch)."""
    stages = pytest.importorskip("lightning_pose.pipelines.stages")
    torch = pytest.importorskip("torch")
    rng = np.random.default_rng(0)
    n, k = 400, 4
    xy = rng.uniform(0, 1120, size=(n, k, 2)).astype(np.float32)
    conf = rng.uniform(0, 1, size=(n, k)).astype(np.float32)
    conf[:5] = 0.01  # the first frames have no usable anchors: full frame

    got, fallback = boxes(xy, conf, frame_hw=(1120, 1120), detector_confidence_thresh=thresh, **box)

    stage = stages.KeypointBboxStage(
        keypoint_names=[f"k{i}" for i in range(k)],
        crop_ratio=box.get("crop_ratio"),
        crop_height=box.get("crop_size"),
        crop_width=box.get("crop_size"),
        confidence_thresh=thresh,
    )
    want = stage(torch.from_numpy(xy), torch.from_numpy(conf), 1120, 1120).numpy().astype(np.int64)
    np.testing.assert_array_equal(got, want)
    assert fallback == stage.num_fallback
