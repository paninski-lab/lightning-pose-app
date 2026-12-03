"""Crop-and-zoom boxes from Lightning Pose's own code (never re-implemented here).

``KeypointBboxStage`` (``lightning_pose.pipelines.stages``) is the stage ``litpose predict
--detector`` runs: an anchor is usable when finite and at least the confidence threshold,
the box is centred on the usable anchors' mean and sized by ``crop_ratio`` or a fixed size,
and a frame with too few usable anchors reuses the previous box (or the full frame).
LPA calls it for the training boxes, so they come from the same code as inference boxes.

``litpose create_bbox`` has no confidence threshold yet; once it has, the chain can call
the CLI instead.

lightning_pose and torch are imported when a box is needed: the app runs where LP is
installed, and its tests can stand in a fake.
"""

from __future__ import annotations

import numpy as np

from litpose_app.cropzoom import CropZoomConfig


def _lp():
    import torch
    from lightning_pose.pipelines.stages import KeypointBboxStage

    return torch, KeypointBboxStage


def _run_stage(
    xy: np.ndarray,
    confidence: np.ndarray,
    anchors: list[str],
    frame_hw: tuple[int, int],
    thresh: float,
    crop_ratio: float | None = None,
    crop_size: int | None = None,
) -> tuple[np.ndarray, int]:
    torch, KeypointBboxStage = _lp()
    stage = KeypointBboxStage(
        keypoint_names=list(anchors),
        anchor_keypoints=list(anchors),
        crop_ratio=crop_ratio,
        crop_height=crop_size,
        crop_width=crop_size,
        confidence_thresh=thresh,
    )
    boxes = stage(
        torch.from_numpy(np.ascontiguousarray(xy, dtype=np.float32)),
        torch.from_numpy(np.ascontiguousarray(confidence, dtype=np.float32)),
        int(frame_hw[0]),
        int(frame_hw[1]),
    )
    return np.asarray(boxes.numpy()).astype(np.int64), stage.num_fallback


def anchor_boxes(
    xy: np.ndarray,
    confidence: np.ndarray,
    anchors: list[str],
    cz: CropZoomConfig,
    frame_hw: tuple[int, int],
) -> tuple[np.ndarray, int]:
    """LP's boxes ``[x, y, h, w]`` per frame for this setting, and the fallback frame count.

    Args:
        xy: (frames, anchors, 2) anchor coordinates.
        confidence: (frames, anchors) detector confidence.
        anchors: the anchor keypoint names, in ``xy`` order.
        frame_hw: frame height and width (the box before any frame has enough anchors).
    """
    return _run_stage(
        xy, confidence, anchors, frame_hw, cz.confidence_thresh,
        crop_ratio=cz.crop_ratio, crop_size=cz.crop_size,
    )


def anchor_centres(
    xy: np.ndarray, confidence: np.ndarray, anchors: list[str], thresh: float
) -> np.ndarray:
    """Each frame's box centre by LP's rule (whole pixels); NaN before any frame has one.

    LP's stage with a 0-pixel fixed box: its top-left corner is the centre, truncated as
    LP truncates. A frame with too few anchors reuses the previous centre, and before the
    first usable frame LP gives the full frame, which has no centre.
    """
    boxes, _ = _run_stage(xy, confidence, anchors, (-1, -1), thresh, crop_size=0)
    centres = boxes[:, :2].astype(float)
    centres[boxes[:, 2] == -1] = np.nan  # LP's full-frame fallback (h = -1 here)
    return centres
