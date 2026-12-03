"""Training boxes from LP's ``KeypointBboxStage``, the box stage ``litpose predict --detector`` runs.

``litpose create_bbox`` has no confidence threshold yet (LP #543). Until it has, LPA calls
LP's stage so the training crops come from the same code and threshold as inference.
"""

from __future__ import annotations

import numpy as np

from litpose_app.cropzoom import CropZoomConfig


def training_boxes(
    xy: np.ndarray,
    confidence: np.ndarray,
    keypoints: list[str],
    cz: CropZoomConfig,
    frame_hw: tuple[int, int],
) -> np.ndarray:
    """One ``[x, y, h, w]`` box per frame from (frames, keypoints, 2) detector predictions."""
    import torch
    from lightning_pose.pipelines.stages import KeypointBboxStage

    stage = KeypointBboxStage(
        keypoint_names=keypoints,
        anchor_keypoints=cz.anchor_keypoints,
        crop_ratio=cz.crop_ratio,
        crop_height=cz.crop_size,
        crop_width=cz.crop_size,
        confidence_thresh=cz.detector_confidence_thresh,
    )
    boxes = stage(
        torch.from_numpy(xy.astype(np.float32)),
        torch.from_numpy(confidence.astype(np.float32)),
        frame_hw[0],
        frame_hw[1],
    )
    print(f"[LPA] {stage.num_fallback} frames had too few usable anchors and reused the previous box.")
    return boxes.numpy().astype(np.int64)
