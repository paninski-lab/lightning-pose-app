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
    # Labeled frames aren't consecutive video frames, so each gets its own box: LP's stage
    # forward-fills a frame with too few confident anchors from the previous one, and after
    # reset() from the full frame instead.
    boxes, fallbacks = [], 0
    for i in range(len(xy)):
        stage.reset()
        boxes.append(stage(
            torch.from_numpy(xy[i : i + 1].astype(np.float32)),
            torch.from_numpy(confidence[i : i + 1].astype(np.float32)),
            frame_hw[0],
            frame_hw[1],
        ))
        fallbacks += stage.num_fallback
    print(f"[LPA] {fallbacks} frames had too few usable anchors and were cropped to the full frame.")
    return torch.cat(boxes).numpy().astype(np.int64)
