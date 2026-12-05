"""Crop and zoom (LP "cropzoom"): a pose model trained on crops around the animal.

A crop-and-zoom pose model is an ordinary LP model folder plus ``cropzoom.yaml``, which
names its detector (an ordinary single-view model in the same project, by model name)
and the box setting. LPA only uses it to call LP: the chain in
``tasks/cropzoom_train.py`` for training, ``litpose predict --detector`` for inference.

LP writes the crops into the detector's folder, so one detector has one box setting.
"""

from __future__ import annotations

import json
import logging
import os
import warnings
from collections.abc import Iterator
from pathlib import Path

import cv2
import numpy as np
import pandas as pd
import yaml
from pydantic import BaseModel, model_validator

from litpose_app.utils.fix_empty_first_row import fix_empty_first_row

logger = logging.getLogger(__name__)

CROPZOOM_FILE = "cropzoom.yaml"
DEFAULT_CONFIDENCE_THRESH = 0.5


class CropZoomConfig(BaseModel):
    """Contents of ``cropzoom.yaml``. Exactly one of crop_size and crop_ratio is set."""

    detector: str
    crop_ratio: float | None = None
    crop_size: int | None = None
    # Empty means all keypoints.
    anchor_keypoints: list[str] = []
    detector_confidence_thresh: float = DEFAULT_CONFIDENCE_THRESH

    @model_validator(mode="after")
    def _check(self) -> CropZoomConfig:
        if (self.crop_ratio is None) == (self.crop_size is None):
            raise ValueError("Give exactly one of crop_ratio and crop_size.")
        if self.crop_ratio is not None and self.crop_ratio <= 1:
            raise ValueError("crop_ratio must be more than 1.")
        if self.crop_size is not None and self.crop_size <= 0:
            raise ValueError("crop_size must be a positive number of pixels.")
        if not 0 <= self.detector_confidence_thresh < 1:
            raise ValueError("detector_confidence_thresh must be at least 0 and less than 1.")
        return self

    def same_box(self, other: CropZoomConfig) -> bool:
        """Whether two settings make the same training crops."""
        return self.model_dump(exclude={"detector", "anchor_keypoints"}) == other.model_dump(
            exclude={"detector", "anchor_keypoints"}
        ) and sorted(self.anchor_keypoints) == sorted(other.anchor_keypoints)

    def predict_args(self, detector_dir: Path) -> list[str]:
        """The ``litpose predict`` options that run this pose model behind its detector."""
        args = ["--detector", str(detector_dir)]
        if self.crop_size is not None:
            args += ["--crop_size", str(self.crop_size)]
        else:
            args += ["--crop_ratio", str(self.crop_ratio)]
        if self.anchor_keypoints:
            args += ["--anchor_keypoints", ",".join(self.anchor_keypoints)]
        return args + ["--detector_confidence_thresh", str(self.detector_confidence_thresh)]


def read_cropzoom(model_dir: Path) -> CropZoomConfig | None:
    """The model's crop-and-zoom setting, or None for an ordinary model."""
    path = model_dir / CROPZOOM_FILE
    if not path.is_file():
        return None
    return CropZoomConfig.model_validate(yaml.safe_load(path.read_text()) or {})


def cropzoom_models(model_base: Path) -> Iterator[tuple[Path, CropZoomConfig]]:
    """The crop-and-zoom models directly in ``model_base``. One whose ``cropzoom.yaml`` can't be
    read is skipped with a warning, so it doesn't break requests about the others."""
    for d in sorted(model_base.iterdir()):
        if not d.is_dir():
            continue
        try:
            cz = read_cropzoom(d)
        except Exception as e:
            logger.warning(
                "Model %s skipped: its %s could not be read (%s), so its detector can't be "
                "protected from rename.",
                d.name,
                CROPZOOM_FILE,
                e,
            )
            continue
        if cz is not None:
            yield d, cz


def write_cropzoom(model_dir: Path, cz: CropZoomConfig) -> None:
    tmp = model_dir / (CROPZOOM_FILE + ".tmp")
    tmp.write_text(yaml.safe_dump(cz.model_dump(), sort_keys=False))
    os.replace(tmp, model_dir / CROPZOOM_FILE)


def read_status(model_dir: Path) -> str | None:
    try:
        return json.loads((model_dir / "train_status.json").read_text()).get("status")
    except Exception:
        return None


def detector_problem(model_base: Path, name: str) -> str | None:
    """Why the detector can't be used yet (gone, failed, still training), or None."""
    status = read_status(model_base / name)
    if not (model_base / name / "config.yaml").is_file() or status is None:
        return f"Detector model '{name}' was not found."
    if status in ("FAILED", "CANCELED"):
        return f"Detector model '{name}' {status.lower()}; train it again or pick another detector."
    if status != "COMPLETED":
        return f"Detector model '{name}' has not finished training."
    return None


def label_csv_path(config: dict) -> Path:
    """The absolute label file of a single-view model config."""
    data = config.get("data") or {}
    return Path(data.get("data_dir") or ".") / data["csv_file"]


def read_labels(csv: Path) -> pd.DataFrame:
    return fix_empty_first_row(pd.read_csv(csv, header=[0, 1, 2], index_col=0))


def keypoint_xy(df: pd.DataFrame, keypoints: list[str]) -> np.ndarray:
    """(frames, keypoints, 2) x/y of a label or predictions file; NaN where missing."""
    scorer = df.columns[0][0]
    return np.stack(
        [df[[(scorer, kp, "x"), (scorer, kp, "y")]].to_numpy(dtype=float) for kp in keypoints],
        axis=1,
    )


def keypoint_names(df: pd.DataFrame) -> list[str]:
    return list(dict.fromkeys(c[1] for c in df.columns if c[2] == "x"))


def frame_hw(data_dir: Path, image: str) -> tuple[int, int]:
    img = cv2.imread(str(data_dir / image))
    if img is None:
        raise ValueError(f"Could not read {data_dir / image}.")
    return img.shape[0], img.shape[1]


def suggest_crop_size(
    labels: pd.DataFrame, anchors: list[str], hw: tuple[int, int], crop_size: int | None
) -> tuple[int | None, dict[str, float]]:
    """A fixed crop size from the labels alone, and each keypoint's share of labels inside it.

    Each labeled frame's centre is the mean of its labeled anchors; it needs a side of twice
    the largest x or y distance from there to a labeled keypoint. The suggestion is the 99th
    percentile x 1.1, up to a multiple of 32, capped at the frame. Coverage is for
    ``crop_size``, or the suggestion when that is None.
    """
    names = keypoint_names(labels)
    xy = keypoint_xy(labels, names)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # frames with no labeled anchor
        centres = np.nanmean(keypoint_xy(labels, anchors or names), axis=1)  # (frames, 2)
    has = np.isfinite(centres).all(axis=1)
    xy, centres = xy[has], centres[has]
    dist = np.abs(xy - centres[:, None, :]).max(axis=2)  # (frames, keypoints); NaN unlabeled
    if not len(dist):
        return None, {}
    sides = 2 * np.nanmax(dist, axis=1)
    want = np.percentile(sides, 99) * 1.1
    suggested = min(int(np.ceil(want / 32)) * 32, min(hw))
    size = crop_size or suggested
    labeled = np.isfinite(dist)
    inside = dist <= size / 2
    coverage = {
        kp: float(inside[labeled[:, i], i].mean()) for i, kp in enumerate(names) if labeled[:, i].any()
    }
    return suggested, coverage
