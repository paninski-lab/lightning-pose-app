"""Crop and zoom (LP "cropzoom"): a detector model finds the animal, a pose model is trained on crops.

Two LPA files say how to call LP; everything LP needs stays in LP's own files.

- ``cropzoom.yaml`` in a pose model folder names its detector (by model name, as
  ``ensemble.yaml`` names EKS members) and the box setting used for its training crops
  and for ``litpose predict --detector``.
- ``detector.yaml`` in a detector model folder lists the keypoints it was trained on
  when that is a subset of the project's. LPA then writes the detector's own label file,
  ``detector/detector_labels.csv``, in its folder, from a project label file, before each use.

LP writes the crops and the cropped labels into the detector's folder, so one detector
has one box setting (the second pose model on a detector must use the first one's).

Training boxes come from LPA, not ``litpose create_bbox``: create_bbox uses every anchor
keypoint however low its confidence, and a non-finite anchor gives a meaningless box.
``anchor_boxes`` applies the rule of LP's inference stage (``pipelines/stages.py``
``KeypointBboxStage``, used by ``litpose predict --detector``), so the training crops and
the inference boxes come from the same rule and the same confidence threshold.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pandas as pd
import yaml
from pydantic import BaseModel, model_validator

CROPZOOM_FILE = "cropzoom.yaml"
DETECTOR_FILE = "detector.yaml"
# In a subfolder: LP copies the training label file into the model folder by name,
# and refuses (SameFileError) when that is the file itself.
DETECTOR_LABELS = "detector/detector_labels.csv"

# What `litpose train --detector_model` needs to finish without cropped videos.
TRAIN_OVERRIDES = ["eval.predict_vids_after_training=false"]

#: The detector confidence below which an anchor keypoint is left out of the box.
DEFAULT_CONFIDENCE_THRESH = 0.5
#: As LP's ``pipelines/stages.py``: a frame with fewer usable anchors reuses the previous box.
MIN_ANCHORS = 2
#: An anchor keypoint whose mean detector confidence on the labeled frames is below this
#: is usually dropped from every box: worth a warning.
LOW_CONFIDENCE = 0.1
#: The suggested fixed crop size holds this percentile of the labeled frames' needed size,
#: plus a margin, rounded up to a multiple of CROP_SIZE_STEP.
CROP_SIZE_PERCENTILE = 99
CROP_SIZE_MARGIN = 1.1
CROP_SIZE_STEP = 32
#: A keypoint with a smaller share of its labels inside the training crops gets a warning.
MIN_COVERAGE = 0.95
#: Per-keypoint share of labels inside the training crops, written by the crop step.
COVERAGE_FILE = "cropzoom_coverage.json"


class CropZoomConfig(BaseModel):
    """Contents of ``cropzoom.yaml``. Exactly one of crop_ratio and crop_size is set."""

    detector: str
    crop_ratio: float | None = None
    crop_size: int | None = None
    # Empty means every detector keypoint.
    anchor_keypoints: list[str] = []
    # Anchors below this detector confidence are left out of the box, in training and
    # inference. None (files from before the setting) means 0: every anchor is used.
    detector_confidence_thresh: float | None = None

    @property
    def confidence_thresh(self) -> float:
        return self.detector_confidence_thresh or 0.0

    @model_validator(mode="after")
    def _one_box_size(self) -> CropZoomConfig:
        if (self.crop_ratio is None) == (self.crop_size is None):
            raise ValueError("Give exactly one of crop_ratio and crop_size.")
        if not 0 <= self.confidence_thresh < 1:
            raise ValueError("detector_confidence_thresh must be from 0 up to (not including) 1.")
        if self.crop_ratio is not None and self.crop_ratio <= 1:
            raise ValueError("crop_ratio must be greater than 1.")
        if self.crop_size is not None and self.crop_size <= 0:
            raise ValueError("crop_size must be a positive number of pixels.")
        return self

    def same_box(self, other: CropZoomConfig) -> bool:
        """Whether two settings make the same training crops."""
        return (
            self.crop_ratio == other.crop_ratio
            and self.crop_size == other.crop_size
            and sorted(self.anchor_keypoints) == sorted(other.anchor_keypoints)
            and self.confidence_thresh == other.confidence_thresh
        )

    def box_args(self) -> list[str]:
        """``--crop_ratio``/``--crop_size`` and ``--anchor_keypoints`` for ``litpose predict``."""
        args = (
            ["--crop_ratio", str(self.crop_ratio)]
            if self.crop_ratio is not None
            else ["--crop_size", str(self.crop_size)]
        )
        if self.anchor_keypoints:
            args += ["--anchor_keypoints", ",".join(self.anchor_keypoints)]
        return args

    def predict_args(self, detector_dir: Path) -> list[str]:
        """The ``litpose predict`` options that run this pose model behind its detector."""
        return [
            "--detector", str(detector_dir), *self.box_args(),
            "--detector_confidence_thresh", str(self.confidence_thresh),
        ]


class DetectorConfig(BaseModel):
    """Contents of ``detector.yaml``: the project keypoints the detector trains on."""

    keypoints: list[str]
    # The project label file it was created from, as the config named it (relative to data_dir).
    label_file: str


def read_cropzoom(model_dir: Path) -> CropZoomConfig | None:
    """The model's crop-and-zoom setting, or None for an ordinary model."""
    path = model_dir / CROPZOOM_FILE
    if not path.is_file():
        return None
    return CropZoomConfig.model_validate(yaml.safe_load(path.read_text()) or {})


def write_cropzoom(model_dir: Path, cz: CropZoomConfig) -> None:
    _write_yaml_atomic(model_dir / CROPZOOM_FILE, cz.model_dump())


def read_detector(model_dir: Path) -> DetectorConfig | None:
    """The detector's keypoint subset, or None when it trains on the project label file."""
    path = model_dir / DETECTOR_FILE
    if not path.is_file():
        return None
    return DetectorConfig.model_validate(yaml.safe_load(path.read_text()) or {})


def write_detector(model_dir: Path, det: DetectorConfig) -> None:
    _write_yaml_atomic(model_dir / DETECTOR_FILE, det.model_dump())


def _write_yaml_atomic(path: Path, data: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(yaml.safe_dump(data, default_flow_style=False, sort_keys=False))
    os.replace(tmp, path)


def write_detector_labels(source_csv: Path, keypoints: list[str], dest: Path) -> None:
    """Write ``dest``: the rows of ``source_csv`` with only the given keypoints' columns.

    Raises ValueError if a keypoint is not in the source file.
    """
    df = pd.read_csv(source_csv, header=[0, 1, 2], index_col=0)
    present = set(df.columns.get_level_values(1))
    missing = [kp for kp in keypoints if kp not in present]
    if missing:
        raise ValueError(f"{source_csv.name} has no column for {', '.join(missing)}.")
    columns = [c for kp in keypoints for c in df.columns if c[1] == kp]
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".csv.tmp")
    df[columns].to_csv(tmp)
    os.replace(tmp, dest)


def label_csv_path(config: dict) -> Path:
    """The absolute label file of a single-view model config (csv_file is relative to data_dir)."""
    data = config.get("data") or {}
    csv_file = data.get("csv_file")
    if not isinstance(csv_file, str):
        raise ValueError("Crop and zoom needs a single-view model (one csv_file).")
    path = Path(csv_file)
    if not path.is_absolute():
        path = Path(data.get("data_dir") or ".") / path
    return path


def read_status(model_dir: Path) -> str | None:
    """The status in train_status.json, or None when there is none (or it can't be read)."""
    try:
        return json.loads((model_dir / "train_status.json").read_text()).get("status")
    except Exception:
        return None


def has_checkpoint(model_dir: Path) -> bool:
    """Whether LP saved a checkpoint (``*.ckpt``) anywhere in the model folder."""
    return next(model_dir.rglob("*.ckpt"), None) is not None


#: A detector with no train_status.json and no checkpoint (copied in before training).
UNTRAINED = "UNTRAINED"


def detector_status(det_dir: Path) -> str | None:
    """The detector's training status, also for one trained outside the app.

    With no train_status.json (a model trained with the CLI and copied in), a checkpoint
    means COMPLETED, and none means ``UNTRAINED``.
    """
    if not (det_dir / "train_status.json").exists():
        return "COMPLETED" if has_checkpoint(det_dir) else UNTRAINED
    return read_status(det_dir)


def detector_dir(model_base: Path, cz: CropZoomConfig) -> Path:
    return (model_base / cz.detector).resolve()


def detector_problem(model_base: Path, cz: CropZoomConfig) -> str | None:
    """Why the detector can't be used now (missing, failed, not finished), or None if it can."""
    det = detector_dir(model_base, cz)
    if not (det / "config.yaml").is_file():
        return f"Detector model '{cz.detector}' was not found (deleted or renamed?)."
    status = detector_status(det)
    if status == UNTRAINED:
        return (
            f"Detector model '{cz.detector}' has no train_status.json and no checkpoint, "
            "so it has not been trained."
        )
    if status in ("FAILED", "CANCELED"):
        return f"Detector model '{cz.detector}' {status.lower()}; train it again or pick another detector."
    if status != "COMPLETED":
        return f"Detector model '{cz.detector}' has not finished training."
    return None


def detector_preds_dir(det_dir: Path, det_csv: Path) -> Path:
    """Where ``litpose predict`` puts the detector's predictions on a label file (and LPA the boxes)."""
    return det_dir / "image_preds" / det_csv.name


def crop_prep_commands(det_dir: Path, det_csv: Path, pose_csv: Path) -> tuple[list[str], list[str]]:
    """The LP commands before and after LPA writes the training boxes (``write_training_boxes``).

    The detector predicts on its own label file (with a keypoint subset, LP exits 1 when
    it predicts on a label file with more keypoints); LPA turns those predictions into
    ``bbox.csv``; ``litpose crop`` crops the pose label file with them. ``--overwrite``
    makes the detector predict again, so labels added since the last run get boxes.
    """
    return (
        ["litpose", "predict", str(det_dir), str(det_csv), "--overwrite", "--skip_viz"],
        ["litpose", "crop", str(det_dir), str(pose_csv), "--bbox_dir", str(detector_preds_dir(det_dir, det_csv))],
    )


def anchor_boxes(
    xy: np.ndarray,
    confidence: np.ndarray,
    cz: CropZoomConfig,
    frame_hw: Callable[[], tuple[int, int]],
) -> tuple[np.ndarray, int]:
    """Per-frame boxes ``[x, y, h, w]`` from anchor keypoints, by LP's inference rule.

    The same rule as ``KeypointBboxStage`` in LP's ``pipelines/stages.py`` (what
    ``litpose predict --detector`` runs), in the same float32 arithmetic: an anchor is
    usable when its coordinates are finite and (with a threshold above 0) its confidence is
    at least the threshold. The box is centred on the mean of the usable anchors and is
    ``crop_ratio`` times their larger span, rounded up to an even number of pixels, or the
    fixed ``crop_size``. A frame with fewer than ``MIN_ANCHORS`` usable anchors reuses the
    previous frame's box, or the full frame (``frame_hw()``) when there is none yet.

    Args:
        xy: (frames, anchors, 2) anchor coordinates.
        confidence: (frames, anchors) detector confidence.

    Returns:
        int64 boxes (frames, 4) and the number of frames that used a fallback box.
    """
    xy = np.asarray(xy, dtype=np.float32)
    confidence = np.asarray(confidence, dtype=np.float32)
    thresh = cz.confidence_thresh
    usable = np.isfinite(xy).all(axis=2)
    if thresh > 0:
        usable &= confidence >= np.float32(thresh)
    min_anchors = min(MIN_ANCHORS, xy.shape[1])
    boxes = np.zeros((len(xy), 4), dtype=np.int64)
    prev: np.ndarray | None = None
    fallback = 0
    for i in range(len(xy)):
        pts = xy[i][usable[i]]
        if len(pts) < min_anchors:
            fallback += 1
            if prev is None:
                h, w = frame_hw()
                prev = np.array([0, 0, h, w], dtype=np.int64)
            boxes[i] = prev
            continue
        centroid = pts.sum(axis=0) / np.float32(len(pts))
        if cz.crop_size is not None:
            size = cz.crop_size + cz.crop_size % 2
        else:
            span = (pts.max(axis=0) - pts.min(axis=0)).max()
            size = int(np.ceil(span * np.float32(cz.crop_ratio)))
            size += size % 2
        topleft = (centroid - np.float32(size // 2)).astype(np.int64)  # truncates toward zero, as LP
        prev = np.array([topleft[0], topleft[1], size, size], dtype=np.int64)
        boxes[i] = prev
    return boxes, fallback


def anchor_centres(xy: np.ndarray, confidence: np.ndarray, thresh: float) -> np.ndarray:
    """Each frame's box centre by the rule of ``anchor_boxes``; NaN before any frame has one."""
    xy = np.asarray(xy, dtype=np.float32)
    confidence = np.asarray(confidence, dtype=np.float32)
    usable = np.isfinite(xy).all(axis=2)
    if thresh > 0:
        usable &= confidence >= np.float32(thresh)
    min_anchors = min(MIN_ANCHORS, xy.shape[1])
    centres = np.full((len(xy), 2), np.nan, dtype=np.float32)
    prev = None
    for i in range(len(xy)):
        pts = xy[i][usable[i]]
        if len(pts) >= min_anchors:
            prev = pts.sum(axis=0) / np.float32(len(pts))
        if prev is not None:
            centres[i] = prev
    return centres


def keypoint_xy(df: pd.DataFrame, keypoints: list[str]) -> np.ndarray:
    """(frames, keypoints, 2) x/y of a label or predictions file (NaN where unlabeled)."""
    scorer = df.columns[0][0]
    return np.stack(
        [df[[(scorer, kp, "x"), (scorer, kp, "y")]].to_numpy(dtype=float) for kp in keypoints], axis=1
    )


def needed_sides(labels_xy: np.ndarray, centres: np.ndarray) -> np.ndarray:
    """Per frame, the side of the square around ``centres`` that holds every labeled keypoint.

    Twice the largest x or y distance from the centre to a labeled keypoint; NaN for a frame
    without a centre or labels.
    """
    with np.errstate(invalid="ignore"):
        dist = np.abs(labels_xy - centres[:, None, :]).max(axis=2)  # (frames, keypoints)
    out = np.full(len(labels_xy), np.nan)
    has = np.isfinite(dist).any(axis=1)
    out[has] = 2 * np.nanmax(dist[has], axis=1)
    return out


def suggest_crop_size(sides: np.ndarray, frame_hw: tuple[int, int] | None) -> int | None:
    """The suggested fixed crop size: the 99th percentile needed side + 10%, up to a multiple of 32.

    Capped at the frame's smaller side (made even). None without any frame to go on.
    """
    sides = sides[np.isfinite(sides)]
    if not len(sides):
        return None
    want = np.percentile(sides, CROP_SIZE_PERCENTILE) * CROP_SIZE_MARGIN
    size = max(CROP_SIZE_STEP, int(np.ceil(want / CROP_SIZE_STEP)) * CROP_SIZE_STEP)
    if frame_hw is not None:
        cap = min(frame_hw)
        size = min(size, cap - cap % 2)
    return size


def label_coverage(labels: pd.DataFrame, boxes: pd.DataFrame) -> dict[str, float]:
    """Each keypoint's share of its labels inside the box of its frame (``x,y,h,w`` by frame)."""
    keypoints = list(dict.fromkeys(c[1] for c in labels.columns if c[2] == "x"))
    common = [i for i in labels.index if i in boxes.index]
    xy = keypoint_xy(labels.loc[common], keypoints)
    b = boxes.loc[common, ["x", "y", "h", "w"]].to_numpy(dtype=float)
    x0, y0, h, w = (b[:, i][:, None] for i in range(4))
    inside = (xy[..., 0] >= x0) & (xy[..., 0] < x0 + w) & (xy[..., 1] >= y0) & (xy[..., 1] < y0 + h)
    labeled = np.isfinite(xy).all(axis=2)
    return {
        kp: float(inside[labeled[:, i], i].mean())
        for i, kp in enumerate(keypoints)
        if labeled[:, i].any()
    }


def low_coverage(coverage: dict[str, float]) -> list[str]:
    return [kp for kp, share in coverage.items() if share < MIN_COVERAGE]


def write_coverage(model_dir: Path, coverage: dict[str, float]) -> None:
    tmp = model_dir / (COVERAGE_FILE + ".tmp")
    tmp.write_text(json.dumps({"coverage": coverage, "low": low_coverage(coverage), "min": MIN_COVERAGE}))
    os.replace(tmp, model_dir / COVERAGE_FILE)


def read_coverage(model_dir: Path) -> dict | None:
    try:
        return json.loads((model_dir / COVERAGE_FILE).read_text())
    except Exception:
        return None


def read_predictions(preds_csv: Path) -> pd.DataFrame:
    """An LP predictions CSV (scorer, bodyparts, coords header)."""
    return pd.read_csv(preds_csv, header=[0, 1, 2], index_col=0)


def mean_confidence(preds: pd.DataFrame) -> dict[str, float]:
    """Each keypoint's mean detector confidence (likelihood) over the predicted frames."""
    lik = preds.loc[:, preds.columns.get_level_values(2) == "likelihood"]
    return {c[1]: float(lik[c].mean()) for c in lik.columns}


def low_confidence_warnings(conf: dict[str, float], anchors: list[str], detector: str) -> list[str]:
    """One warning per anchor keypoint whose mean confidence is below ``LOW_CONFIDENCE``."""
    return [
        f"Detector '{detector}' has mean confidence {conf[kp]:.2f} for anchor keypoint {kp} on "
        f"the labeled frames, so it is usually left out of the box. Leave {kp} out of the "
        "anchor keypoints, or train the detector longer."
        for kp in (anchors or list(conf))
        if kp in conf and conf[kp] < LOW_CONFIDENCE
    ]


def write_training_boxes(
    preds_csv: Path, bbox_csv: Path, cz: CropZoomConfig, frame_hw: Callable[[], tuple[int, int]]
) -> dict:
    """Write ``bbox.csv`` for ``litpose crop --bbox_dir`` from the detector's predictions.

    The format is create_bbox's: the frame paths as index, then integer ``x,y,h,w``.
    Returns counts for the log: frames, fallback frames, median and 90th percentile box side.
    """
    preds = read_predictions(preds_csv)
    bodyparts = list(dict.fromkeys(c[1] for c in preds.columns if c[2] == "x"))
    anchors = cz.anchor_keypoints or bodyparts
    missing = [kp for kp in anchors if kp not in bodyparts]
    if missing:
        raise ValueError(f"the detector's predictions have no keypoint {', '.join(missing)}")
    scorer = preds.columns[0][0]
    xy = np.stack(
        [preds[[(scorer, kp, "x"), (scorer, kp, "y")]].to_numpy(dtype=float) for kp in anchors], axis=1
    )
    confidence = preds[[(scorer, kp, "likelihood") for kp in anchors]].to_numpy(dtype=float)
    boxes, fallback = anchor_boxes(xy, confidence, cz, frame_hw)
    out = pd.DataFrame(boxes, index=pd.Index(list(preds.index)), columns=["x", "y", "h", "w"])
    tmp = bbox_csv.with_suffix(".csv.tmp")
    out.to_csv(tmp, lineterminator="\n")
    os.replace(tmp, bbox_csv)
    sizes = boxes[:, 2] if len(boxes) else np.zeros(1)
    return {
        "frames": len(boxes),
        "fallback": fallback,
        "median": float(np.median(sizes)),
        "p90": float(np.percentile(sizes, 90)),
    }


def train_command(config_path: Path, model_dir: Path, det_dir: Path) -> list[str]:
    return [
        "litpose", "train", str(config_path),
        "--output_dir", str(model_dir),
        "--detector_model", str(det_dir),
        "--overrides", *TRAIN_OVERRIDES,
    ]


def trained_paths(det_dir: Path, csv_file: str) -> dict[str, str]:
    """The data paths ``litpose train --detector_model`` saves in a pose model's config.

    ``csv_file`` is the saved csv_file (``.../cropped_<name>``) or the original label file.
    """
    name = Path(csv_file).name
    if name.startswith("cropped_"):
        name = name[len("cropped_"):]
    return {
        "data_dir": str(det_dir / "cropped_images"),
        "video_dir": str(det_dir / "cropped_videos"),
        "csv_file": str(det_dir / "image_preds" / name / f"cropped_{name}"),
        "test_videos_directory": str(det_dir / "cropped_videos"),
    }


def is_trained_pose_config(config: dict) -> bool:
    """Whether a crop-and-zoom pose model's config is the one ``litpose train --detector_model`` saved.

    LP replaces the data paths with the detector's crops when it trains, so a trained config
    names ``cropped_<labels>.csv`` or a ``cropped_images`` folder. Until then the config names
    the project's label file and folder, wherever the project is now.
    """
    data = config.get("data")
    if not isinstance(data, dict):
        return False
    csv_file, data_dir = data.get("csv_file"), data.get("data_dir")
    return (isinstance(csv_file, str) and Path(csv_file).name.startswith("cropped_")) or (
        isinstance(data_dir, str) and Path(data_dir).name == "cropped_images"
    )


def repoint_pose_config(config: dict, det_dir: Path) -> bool:
    """Point a trained crop-and-zoom pose model's config at ``det_dir``. Returns whether it changed.

    An untrained one (see ``is_trained_pose_config``) is not touched: it trains from the
    project label file, and LP replaces those paths when it trains.
    """
    if not is_trained_pose_config(config):
        return False
    data = config["data"]
    want = trained_paths(det_dir, data["csv_file"])
    changed = False
    for key in ("data_dir", "video_dir", "csv_file"):
        if data.get(key) != want[key]:
            data[key] = want[key]
            changed = True
    ev = config.get("eval")
    if isinstance(ev, dict) and ev.get("test_videos_directory") != want["test_videos_directory"]:
        ev["test_videos_directory"] = want["test_videos_directory"]
        changed = True
    return changed
