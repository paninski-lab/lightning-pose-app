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
"""

from __future__ import annotations

import json
import os
from pathlib import Path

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


class CropZoomConfig(BaseModel):
    """Contents of ``cropzoom.yaml``. Exactly one of crop_ratio and crop_size is set."""

    detector: str
    crop_ratio: float | None = None
    crop_size: int | None = None
    # Empty means every detector keypoint.
    anchor_keypoints: list[str] = []
    detector_confidence_thresh: float | None = None

    @model_validator(mode="after")
    def _one_box_size(self) -> CropZoomConfig:
        if (self.crop_ratio is None) == (self.crop_size is None):
            raise ValueError("Give exactly one of crop_ratio and crop_size.")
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
        )

    def box_args(self) -> list[str]:
        """``--crop_ratio``/``--crop_size`` and ``--anchor_keypoints`` for create_bbox and predict."""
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
        args = ["--detector", str(detector_dir), *self.box_args()]
        if self.detector_confidence_thresh is not None:
            args += ["--detector_confidence_thresh", str(self.detector_confidence_thresh)]
        return args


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


def crop_prep_commands(det_dir: Path, det_csv: Path, pose_csv: Path, cz: CropZoomConfig) -> list[list[str]]:
    """The LP commands that make the pose model's training crops in the detector's folder.

    The detector predicts on its own label file (with a keypoint subset, LP exits 1 when
    it predicts on a label file with more keypoints), boxes come from those predictions,
    and the pose label file is cropped with those boxes. ``--overwrite`` makes the
    detector predict again, so labels added since the last run get boxes.
    """
    bbox_dir = det_dir / "image_preds" / det_csv.name
    return [
        ["litpose", "predict", str(det_dir), str(det_csv), "--overwrite", "--skip_viz"],
        ["litpose", "create_bbox", str(det_dir), str(det_csv), *cz.box_args()],
        ["litpose", "crop", str(det_dir), str(pose_csv), "--bbox_dir", str(bbox_dir)],
    ]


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
