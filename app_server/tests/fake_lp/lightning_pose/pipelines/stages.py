"""Stand-in for LP's KeypointBboxStage in LPA tests (see ../../README.md)."""

import json
import os

import numpy as np


class _Boxes:
    def __init__(self, a):
        self._a = a

    def numpy(self):
        return self._a


class KeypointBboxStage:
    def __init__(self, keypoint_names, anchor_keypoints=None, crop_ratio=None, crop_height=None,
                 crop_width=None, confidence_thresh=0.0):
        self.kwargs = {
            "keypoint_names": list(keypoint_names),
            "anchor_keypoints": None if anchor_keypoints is None else list(anchor_keypoints),
            "crop_ratio": crop_ratio,
            "crop_height": crop_height,
            "crop_width": crop_width,
            "confidence_thresh": confidence_thresh,
        }
        self.num_fallback = 0

    def __call__(self, keypoints, confidence, img_height, img_width):
        xy = np.asarray(keypoints, dtype=float)
        log = os.environ.get("FAKE_LP_STAGE_LOG")
        if log:
            with open(log, "a") as f:
                f.write(json.dumps({
                    **self.kwargs,
                    "confidence": np.asarray(confidence, dtype=float).tolist(),
                    "frame_hw": [img_height, img_width],
                }) + "\n")
        side = self.kwargs["crop_height"] if self.kwargs["crop_height"] is not None else 6
        centre = np.nanmean(xy, axis=1)
        topleft = np.trunc(centre - side // 2)
        sides = np.full((len(xy), 2), side)
        return _Boxes(np.concatenate([topleft, sides], axis=1).astype(np.int64))
