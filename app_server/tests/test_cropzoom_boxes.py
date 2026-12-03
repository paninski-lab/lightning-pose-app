"""Crop-and-zoom boxes come from LP's own box stage (``lp_boxes``), and LPA's checks on them.

The first tests run LP's ``KeypointBboxStage`` itself, through ``lp_boxes``, and are skipped
where LP isn't installed (CI). They pin the LP behaviour LPA relies on: the confidence
threshold, the fallback to the previous box or the full frame, and the box centre.
"""

from __future__ import annotations

import numpy as np
import pytest

from litpose_app import lp_boxes
from litpose_app.cropzoom import CropZoomConfig, low_confidence_warnings


@pytest.fixture
def real_lp():
    pytest.importorskip("torch")
    pytest.importorskip("lightning_pose.pipelines.stages")


def boxes(xy, conf, frame_hw=(100, 200), **box):
    cz = CropZoomConfig(detector="det", **(box or {"crop_ratio": 2.0}))
    xy = np.array(xy, dtype=float)
    anchors = [f"k{i}" for i in range(xy.shape[1])]
    return lp_boxes.anchor_boxes(xy, np.array(conf, dtype=float), anchors, cz, frame_hw)


def test_lp_leaves_out_anchors_below_the_threshold(real_lp):
    xy = [[[10, 10], [20, 30], [500, 500]]]
    conf = [[0.9, 0.8, 0.1]]
    got, fallback = boxes(xy, conf, crop_ratio=2.0, detector_confidence_thresh=0.5)
    # centre (15, 20), side 2 * 20 = 40
    assert got.tolist() == [[-5, 0, 40, 40]]
    assert fallback == 0
    got, _ = boxes(xy, conf, crop_ratio=2.0)
    assert got[0, 2] == 2 * 490


def test_lp_reuses_the_previous_box_or_the_full_frame_with_too_few_anchors(real_lp):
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


def test_lp_box_centres_for_the_suggestion(real_lp):
    xy = np.array([[[10, 10], [20, 30]], [[0, 0], [91, 90]], [[40, 40], [50, 50]]], dtype=float)
    conf = np.array([[0.1, 0.9], [0.9, 0.9], [0.9, 0.2]])
    centres = lp_boxes.anchor_centres(xy, conf, ["a", "b"], 0.5)
    # Frame 0 has no box yet; frame 2 keeps frame 1's centre (45.5 truncated as LP does).
    assert np.isnan(centres[0]).all()
    assert centres[1:].tolist() == [[45, 45], [45, 45]]


def test_low_confidence_warning_names_only_the_anchors():
    conf = {"nose": 0.95, "tailtip": 0.0, "tailbase": 0.05}
    assert [w.split(" for anchor keypoint ")[1].split()[0] for w in low_confidence_warnings(conf, [], "det")] == [
        "tailtip", "tailbase",
    ]
    assert low_confidence_warnings(conf, ["nose", "tailbase"], "det")[0].startswith(
        "Detector 'det' has mean confidence 0.05 for anchor keypoint tailbase"
    )


def test_suggested_crop_size_holds_the_99th_percentile_frame_plus_a_margin(fake_lp):
    from litpose_app.cropzoom import needed_sides, suggest_crop_size

    # One anchor pair per frame, centred at (100, 100); one labeled keypoint at distance d.
    n = 200
    xy = np.tile(np.array([[[90.0, 100.0], [110.0, 100.0]]]), (n, 1, 1))
    centres = lp_boxes.anchor_centres(xy, np.ones((n, 2)), ["a", "b"], 0.5)
    d = np.arange(1, n + 1, dtype=float)  # needed side 2d: 2 .. 400
    labels = np.stack([np.stack([100 + d, 100 + 0 * d], 1), np.stack([100 + 0 * d, 100 - d / 2], 1)], 1)
    sides = needed_sides(labels, centres)
    assert sides.tolist() == (2 * d).tolist()
    # p99 of 2..400 is 396.02; * 1.1 = 435.6; up to a multiple of 32: 448.
    assert suggest_crop_size(sides, None) == 448
    # Never bigger than the frame (made even).
    assert suggest_crop_size(sides, (301, 500)) == 300
    assert suggest_crop_size(np.array([np.nan]), None) is None


def test_label_coverage_is_the_share_of_each_keypoints_labels_inside_its_frames_box():
    import pandas as pd

    from litpose_app.cropzoom import label_coverage, low_coverage

    columns = pd.MultiIndex.from_tuples([("s", kp, c) for kp in ("nose", "tail") for c in ("x", "y")])
    labels = pd.DataFrame(
        [[5, 5, 50, 50], [5, 5, 9, 9], [np.nan, np.nan, 5, 5]], index=["a", "b", "c"], columns=columns
    )
    boxes = pd.DataFrame([[0, 0, 10, 10]] * 3, index=["a", "b", "c"], columns=["x", "y", "h", "w"])
    cov = label_coverage(labels, boxes)
    assert cov == {"nose": 1.0, "tail": pytest.approx(2 / 3)}  # unlabeled nose in c doesn't count
    assert low_coverage(cov) == ["tail"]
