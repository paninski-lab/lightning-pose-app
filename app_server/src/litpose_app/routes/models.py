"""RPC endpoints for model management: create, list, delete, rename, and stream training."""

from __future__ import annotations

import json
import logging
import os
import shutil
import time
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Literal

import numpy as np
import pandas as pd
import yaml
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from litpose_app import cropzoom, deps, lp_boxes
from litpose_app.calibration_paths import project_has_calibrations
from litpose_app.cropzoom import CropZoomConfig
from litpose_app.datatypes import Project
from litpose_app.deps import ProjectInfoGetter
from litpose_app.project import ProjectUtil
from litpose_app.project_deletion import model_folder_to_delete

logger = logging.getLogger(__name__)

router = APIRouter()


StatusLiteral = Literal[
    "PENDING",
    "STARTING",
    "STARTED",
    "TRAINING",
    "EVALUATING",
    # LPA's own: making a crop-and-zoom pose model's training crops (before litpose train).
    "PREPARING_CROPS",
    "COMPLETED",
    "FAILED",
    "CANCELED",
    "PAUSED",
]


class DetailedTrainStatus(BaseModel):
    """Per-epoch progress counts from the training process."""

    completed: int | None = None
    total: int | None = None


class TrainStatus(BaseModel):
    """Current state of a training task as persisted in train_status.json."""

    status: StatusLiteral
    pid: int | None = None
    progress: DetailedTrainStatus | None = None
    # Set by LPA when it fails a task before or around LP (for example a deleted detector).
    error: str | None = None


class CreateTrainTaskRequest(BaseModel):
    """Request to create a new training task for a named model."""

    projectKey: str
    modelName: str = Field(..., min_length=1)
    # YAML as string, but we store it verbatim; client may send object -> we will stringify if needed
    configYaml: str
    # A crop-and-zoom pose model: trained on crops made by this detector model.
    cropzoom: CropZoomConfig | None = None
    # A detector trained on these project keypoints only (LPA writes its label file).
    detectorKeypoints: list[str] | None = None


class CreateTrainTaskResponse(BaseModel):
    """Response confirming that the training task was created."""

    ok: bool


class ModelListResponseEntry(BaseModel):
    """Metadata for one model entry returned by listModels."""

    model_name: str
    model_relative_path: str
    model_kind: Literal['normal', 'eks'] = 'normal'
    config: dict | None
    ensemble_config: dict | None = None
    # cropzoom.yaml of a crop-and-zoom pose model; detector.yaml of a keypoint-subset detector.
    cropzoom_config: dict | None = None
    detector_config: dict | None = None
    status: TrainStatus | None = None
    # Only looked up for a model without train_status.json (trained outside the app?).
    has_checkpoint: bool = False
    # A crop-and-zoom pose model's share of labels inside its training crops (coverage gate).
    cropzoom_coverage: dict | None = None


class ListModelsResponse(BaseModel):
    """Response containing all model entries for a project."""

    models: list[ModelListResponseEntry]


class DeleteModelRequest(BaseModel):
    """Request to delete a model directory from disk."""

    projectKey: str
    modelRelativePath: str
    # Must match modelRelativePath. The dialog asks the user to type this path.
    confirmModelPath: str


class RenameModelRequest(BaseModel):
    """Request to rename a model directory within the project's model dir."""

    projectKey: str
    modelRelativePath: str
    newModelName: str


@router.post("/app/v0/rpc/createTrainTask")
def create_train_task(
    request: CreateTrainTaskRequest,
    project_info_getter: ProjectInfoGetter = Depends(deps.project_info_getter),
) -> CreateTrainTaskResponse:
    """Write config.yaml and train_status.json (PENDING) for a new model, ready for the scheduler."""
    project: Project = project_info_getter(request.projectKey)
    if project.paths.model_dir is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Project model_dir is not configured.",
        )

    model_dir = Path(project.paths.model_dir / request.modelName).resolve()

    # Ensure model name maps within model_dir
    try:
        model_dir.relative_to(project.paths.model_dir)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid model name.",
        )

    if model_dir.exists():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Model already exists.",
        )

    config_yaml = request.configYaml
    if request.cropzoom is not None or request.detectorKeypoints is not None:
        if len(project.config.view_names or []) > 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Crop and zoom is for single-view projects only.",
            )
        if request.cropzoom is not None and request.detectorKeypoints is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A crop-and-zoom pose model can't also be a detector.",
            )
    if request.cropzoom is not None:
        _check_cropzoom_pose_model(project, model_dir, request.cropzoom, config_yaml)
    detector: cropzoom.DetectorConfig | None = None
    if request.detectorKeypoints is not None:
        detector, config_yaml = _detector_subset_config(
            project, model_dir, request.detectorKeypoints, config_yaml
        )

    model_dir.mkdir(parents=True, exist_ok=False)

    # Save config.yaml
    (model_dir / "config.yaml").write_text(config_yaml)
    if request.cropzoom is not None:
        cropzoom.write_cropzoom(model_dir, request.cropzoom)
    if detector is not None:
        cropzoom.write_detector(model_dir, detector)
        cropzoom.write_detector_labels(
            cropzoom.label_csv_path(yaml.safe_load(request.configYaml)),
            detector.keypoints,
            model_dir / cropzoom.DETECTOR_LABELS,
        )

    # Create initial train_status.json
    status_path = model_dir / "train_status.json"
    status_json = TrainStatus(status="PENDING").model_dump()
    status_path.write_text(json.dumps(status_json, indent=2))

    # Prepare stdout/stderr files for future training
    (model_dir / "train_stdout.log").touch(exist_ok=True)
    (model_dir / "train_stderr.log").touch(exist_ok=True)

    return CreateTrainTaskResponse(ok=True)


def _bad_request(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


def _parse_config(config_yaml: str) -> dict:
    try:
        config = yaml.safe_load(config_yaml)
    except yaml.YAMLError as e:
        raise _bad_request(f"configYaml is not valid YAML: {e}")
    if not isinstance(config, dict):
        raise _bad_request("configYaml is not a mapping.")
    return config


def _is_context(config: dict) -> bool:
    return str((config.get("model") or {}).get("model_type", "")).endswith("_mhcrnn")


def iter_model_dirs(model_base: Path) -> Iterator[Path]:
    """Model folders (with config.yaml or ensemble.yaml) up to two levels deep, as listModels finds them."""
    if not model_base.is_dir():
        return
    for child in sorted(p for p in model_base.iterdir() if p.is_dir()):
        if (child / "config.yaml").is_file() or (child / "ensemble.yaml").is_file():
            yield child
            continue
        for grandchild in sorted(p for p in child.iterdir() if p.is_dir()):
            if (grandchild / "config.yaml").is_file() or (grandchild / "ensemble.yaml").is_file():
                yield grandchild


def _check_cropzoom_pose_model(
    project: Project, model_dir: Path, cz: cropzoom.CropZoomConfig, config_yaml: str
) -> None:
    """Refuse a crop-and-zoom pose model that LP could not train or run."""
    model_base = Path(project.paths.model_dir).resolve()
    det_dir = cropzoom.detector_dir(model_base, cz)
    try:
        det_dir.relative_to(model_base)
    except ValueError:
        raise _bad_request("Invalid detector model name.")
    if det_dir == model_dir:
        raise _bad_request("A model can't be its own detector.")
    det_config_path = det_dir / "config.yaml"
    if not det_config_path.is_file() or (det_dir / "ensemble.yaml").is_file():
        raise _bad_request(f"Detector model '{cz.detector}' was not found.")
    if cropzoom.read_cropzoom(det_dir) is not None:
        raise _bad_request("A crop-and-zoom pose model can't be a detector.")
    det_config = yaml.safe_load(det_config_path.read_text()) or {}
    if _is_context(det_config):
        raise _bad_request("The detector can't be a context model (LP's --detector does not support them).")
    if not isinstance((det_config.get("data") or {}).get("csv_file"), str):
        raise _bad_request("The detector must be a single-view model.")
    det_status = cropzoom.detector_status(det_dir)
    if det_status == cropzoom.UNTRAINED:
        raise _bad_request(cropzoom.detector_problem(model_base, cz))
    if det_status in ("FAILED", "CANCELED"):
        raise _bad_request(f"Detector model '{cz.detector}' did not finish training.")
    det_keypoints = (det_config.get("data") or {}).get("keypoint_names") or []
    unknown = [kp for kp in cz.anchor_keypoints if kp not in det_keypoints]
    if unknown:
        raise _bad_request(f"The detector has no keypoint {', '.join(unknown)}.")

    config = _parse_config(config_yaml)
    if _is_context(config):
        raise _bad_request("A crop-and-zoom pose model can't be a context model.")
    if (config.get("model") or {}).get("losses_to_use"):
        raise _bad_request("A crop-and-zoom pose model is supervised only (no unsupervised losses).")

    for other in iter_model_dirs(model_base):
        other_cz = cropzoom.read_cropzoom(other)
        if other_cz is None or cropzoom.detector_dir(model_base, other_cz) != det_dir:
            continue
        if not other_cz.same_box(cz):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Pose model '{other.relative_to(model_base).as_posix()}' already uses detector "
                    f"'{cz.detector}' with another box setting. A detector has one box setting, "
                    "because LP writes the crops into the detector's folder."
                ),
            )


def _detector_subset_config(
    project: Project, model_dir: Path, keypoints: list[str], config_yaml: str
) -> tuple[cropzoom.DetectorConfig | None, str]:
    """The detector.yaml and config for a detector trained on some of the project's keypoints.

    The config's label file becomes the detector's own label file in its folder.
    Choosing every keypoint is an ordinary model (no detector.yaml).
    """
    project_keypoints = list(project.config.keypoint_names or [])
    if not keypoints:
        raise _bad_request("Choose at least one keypoint for the detector.")
    unknown = [kp for kp in keypoints if kp not in project_keypoints]
    if unknown:
        raise _bad_request(f"Not a project keypoint: {', '.join(unknown)}.")
    if len(keypoints) < 2:
        raise _bad_request("A detector needs at least 2 keypoints to make a box.")
    # Project order, so the label file's columns are in a stable order.
    keypoints = [kp for kp in project_keypoints if kp in keypoints]
    if keypoints == project_keypoints:
        return None, config_yaml
    config = _parse_config(config_yaml)
    try:
        source = cropzoom.label_csv_path(config)
    except ValueError as e:
        raise _bad_request(str(e))
    if not source.is_file():
        raise _bad_request(f"Label file {source} was not found.")
    data = config.setdefault("data", {})
    label_file = data["csv_file"]
    data["csv_file"] = str(model_dir / cropzoom.DETECTOR_LABELS)
    data["keypoint_names"] = keypoints
    data["num_keypoints"] = len(keypoints)
    if data.get("columns_for_singleview_pca") is not None:
        data["columns_for_singleview_pca"] = list(range(len(keypoints)))
    return (
        cropzoom.DetectorConfig(keypoints=keypoints, label_file=label_file),
        yaml.safe_dump(config, default_flow_style=False, sort_keys=False),
    )


class ListModelsRequest(BaseModel):
    """Request to list all models in a project."""

    projectKey: str


@router.post("/app/v0/rpc/listModels")
def list_models(
    request: ListModelsRequest,
    project_info_getter: ProjectInfoGetter = Depends(deps.project_info_getter),
) -> ListModelsResponse:
    """Return all model entries found in the project's model directory (up to 2 levels deep)."""
    models: list[ModelListResponseEntry] = []
    project: Project = project_info_getter(request.projectKey)
    if project.paths.model_dir is None:
        return ListModelsResponse(models=models)

    model_dir = Path(project.paths.model_dir)
    models = read_models_l1_from_base(model_dir, model_dir)
    for m in models:
        if m.config is None and m.model_kind != 'eks':
            models.extend(
                read_models_l1_from_base(model_dir, model_dir / m.model_relative_path)
            )

    models = [m for m in models if m.config is not None or m.model_kind == 'eks']

    return ListModelsResponse(models=models)


def read_models_l1_from_base(
    model_dir: Path, iter_base: Path
) -> list[ModelListResponseEntry]:
    """Return one ModelListResponseEntry per immediate child directory of iter_base."""
    if not iter_base.exists():
        return []

    def read_model_config(child_path: Path) -> ModelListResponseEntry:
        """Read config/ensemble/status from child_path and return a ModelListResponseEntry."""
        ensemble_path = child_path / "ensemble.yaml"
        config_path = child_path / "config.yaml"
        status_path = child_path / "train_status.json"
        config = None
        ensemble_config = None
        model_kind: Literal['normal', 'eks'] = 'normal'
        status = None

        if ensemble_path.is_file():
            model_kind = 'eks'
            try:
                content = ensemble_path.read_text()
                ensemble_config = yaml.safe_load(content)
            except Exception:
                logger.exception("Failed to read ensemble.yaml for %s", child_path)
        elif config_path.is_file():
            try:
                content = config_path.read_text()
                config = yaml.safe_load(content)
            except Exception:
                logger.exception("Failed to read config.yaml for %s", child_path)

        cropzoom_config = None
        detector_config = None
        for name, setter in ((cropzoom.CROPZOOM_FILE, "cz"), (cropzoom.DETECTOR_FILE, "det")):
            path = child_path / name
            if path.is_file():
                try:
                    loaded = yaml.safe_load(path.read_text())
                except Exception:
                    logger.exception("Failed to read %s for %s", name, child_path)
                    loaded = None
                if setter == "cz":
                    cropzoom_config = loaded
                else:
                    detector_config = loaded

        if status_path.is_file():
            try:
                content = status_path.read_text()
                status_data = json.loads(content)
                status = TrainStatus(**status_data)
            except Exception:
                logger.exception("Failed to read train_status.json for %s", child_path)

        return ModelListResponseEntry(
            model_name=child_path.name,
            model_relative_path=str(child_path.relative_to(model_dir)),
            model_kind=model_kind,
            config=config,
            ensemble_config=ensemble_config,
            cropzoom_config=cropzoom_config,
            detector_config=detector_config,
            status=status,
            cropzoom_coverage=cropzoom.read_coverage(child_path) if cropzoom_config else None,
            has_checkpoint=(
                not status_path.exists()
                and model_kind == 'normal'
                and cropzoom.has_checkpoint(child_path)
            ),
        )

    paths = sorted([p for p in iter_base.iterdir() if p.is_dir()])
    models = [read_model_config(p) for p in paths]

    return models


class GetDetectorConfidenceRequest(BaseModel):
    projectKey: str
    modelRelativePath: str


class GetDetectorConfidenceResponse(BaseModel):
    # Each keypoint's mean confidence on the labeled frames (LP's predictions.csv after
    # training); None until the detector has finished training.
    mean_confidence: dict[str, float] | None = None


@router.post("/app/v0/rpc/getDetectorConfidence")
def get_detector_confidence(
    request: GetDetectorConfidenceRequest,
    project_info_getter: ProjectInfoGetter = Depends(deps.project_info_getter),
) -> GetDetectorConfidenceResponse:
    """A detector's mean confidence per keypoint on the labeled frames, for the anchor warning."""
    project: Project = project_info_getter(request.projectKey)
    if project.paths.model_dir is None:
        return GetDetectorConfidenceResponse()
    model_base = Path(project.paths.model_dir).resolve()
    det_dir = (model_base / request.modelRelativePath).resolve()
    if not det_dir.is_relative_to(model_base):
        raise _bad_request("Not a model in this project.")
    preds_csv = det_dir / "predictions.csv"
    if not preds_csv.is_file():
        return GetDetectorConfidenceResponse()
    try:
        conf = cropzoom.mean_confidence(cropzoom.read_predictions(preds_csv))
    except Exception:
        logger.exception("Could not read %s", preds_csv)
        return GetDetectorConfidenceResponse()
    return GetDetectorConfidenceResponse(mean_confidence=conf)


class SuggestCropSizeRequest(BaseModel):
    projectKey: str
    detector: str
    # The pose model's label file (relative to data_dir); None uses the detector's.
    labelFile: str | None = None
    anchorKeypoints: list[str] = []
    confidenceThresh: float = cropzoom.DEFAULT_CONFIDENCE_THRESH
    # The setting to give the expected coverage for; neither means the suggested size.
    cropSize: int | None = None
    cropRatio: float | None = None


class SuggestCropSizeResponse(BaseModel):
    suggested_crop_size: int | None = None
    # Where the box centres come from: the detector's predictions on the labeled frames,
    # or (detector not trained yet) the labels of the anchor keypoints.
    source: Literal["detector", "labels"] = "labels"
    frames: int = 0
    frame_size: list[int] | None = None
    # Each keypoint's share of its labels inside the crop with the given setting.
    coverage: dict[str, float] = {}


def _frame_hw(data_dir: Path, labels) -> tuple[int, int] | None:
    import cv2

    for frame in list(labels.index)[:5]:
        img = cv2.imread(str(data_dir / frame))
        if img is not None:
            return img.shape[0], img.shape[1]
    return None


@router.post("/app/v0/rpc/suggestCropSize")
def suggest_crop_size(
    request: SuggestCropSizeRequest,
    project_info_getter: ProjectInfoGetter = Depends(deps.project_info_getter),
) -> SuggestCropSizeResponse:
    """A fixed crop size that holds 99% of the labeled frames, and the expected label coverage.

    For each labeled frame the box centre is where LP's box stage centres it (on the
    detector's predictions with the confidence threshold when it has trained, else on the
    labels); the frame needs twice the largest x/y distance from there to a labeled
    keypoint. The coverage uses LP's boxes for the chosen setting.
    """
    project: Project = project_info_getter(request.projectKey)
    if project.paths.model_dir is None:
        raise _bad_request("This project has no model directory.")
    data_dir = Path(project.paths.data_dir).resolve()
    model_base = Path(project.paths.model_dir).resolve()
    det_dir = (model_base / request.detector).resolve()
    if not det_dir.is_relative_to(model_base) or not (det_dir / "config.yaml").is_file():
        raise _bad_request(f"Detector model '{request.detector}' was not found.")
    det_config = yaml.safe_load((det_dir / "config.yaml").read_text()) or {}
    det_keypoints = list((det_config.get("data") or {}).get("keypoint_names") or [])
    anchors = request.anchorKeypoints or det_keypoints

    if request.labelFile:
        label_csv = data_dir / request.labelFile
    else:
        det = cropzoom.read_detector(det_dir)
        label_csv = data_dir / det.label_file if det else cropzoom.label_csv_path(det_config)
    if not label_csv.resolve().is_relative_to(data_dir) or not label_csv.is_file():
        raise _bad_request(f"Label file {label_csv.name} was not found in the project.")
    labels = cropzoom.read_predictions(label_csv)
    keypoints = list(dict.fromkeys(c[1] for c in labels.columns if c[2] == "x"))
    missing = [kp for kp in anchors if kp not in keypoints]
    if missing:
        raise _bad_request(f"{label_csv.name} has no keypoint {', '.join(missing)}.")

    # Anchor positions and confidence per labeled frame.
    source: Literal["detector", "labels"] = "labels"
    anchor_xy = cropzoom.keypoint_xy(labels, anchors)
    anchor_conf = np.ones(anchor_xy.shape[:2])
    preds_csv = det_dir / "predictions.csv"
    if cropzoom.detector_status(det_dir) == "COMPLETED" and preds_csv.is_file():
        try:
            preds = cropzoom.read_predictions(preds_csv)
            common = [i for i in labels.index if i in preds.index]
            if len(common) * 2 >= len(labels):
                labels = labels.loc[common]
                preds = preds.loc[common]
                anchor_xy = cropzoom.keypoint_xy(preds, anchors)
                scorer = preds.columns[0][0]
                anchor_conf = preds[[(scorer, kp, "likelihood") for kp in anchors]].to_numpy(dtype=float)
                source = "detector"
        except Exception:
            logger.exception("Could not read %s", preds_csv)
    thresh = request.confidenceThresh if source == "detector" else 0.0

    labels_xy = cropzoom.keypoint_xy(labels, keypoints)
    try:
        # Box geometry comes from LP's inference stage, as the training and inference boxes do.
        centres = lp_boxes.anchor_centres(anchor_xy, anchor_conf, anchors, thresh)
    except ImportError as e:
        raise _bad_request(f"Suggesting a crop size needs Lightning Pose installed ({e}).")
    frame_hw = _frame_hw(data_dir, labels)
    suggested = cropzoom.suggest_crop_size(cropzoom.needed_sides(labels_xy, centres), frame_hw)

    size = request.cropSize if request.cropSize is not None else (None if request.cropRatio else suggested)
    coverage: dict[str, float] = {}
    if size is not None or request.cropRatio:
        cz = CropZoomConfig(
            detector=request.detector,
            crop_size=size,
            crop_ratio=None if size is not None else request.cropRatio,
            detector_confidence_thresh=thresh,
        )
        boxes, _ = lp_boxes.anchor_boxes(anchor_xy, anchor_conf, anchors, cz, frame_hw or (10**6, 10**6))
        coverage = cropzoom.label_coverage(
            labels, pd.DataFrame(boxes, index=labels.index, columns=["x", "y", "h", "w"])
        )
    return SuggestCropSizeResponse(
        suggested_crop_size=suggested,
        source=source,
        frames=len(labels),
        frame_size=list(frame_hw) if frame_hw else None,
        coverage=coverage,
    )


@router.post("/app/v0/rpc/deleteModel")
def delete_model(
    request: DeleteModelRequest,
    project_info_getter: ProjectInfoGetter = Depends(deps.project_info_getter),
    project_util: ProjectUtil = Depends(deps.project_util),
) -> None:
    """Delete one model folder after the typed path matches and the path is safe."""
    if request.confirmModelPath != request.modelRelativePath:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Type the model path exactly to permanently delete this model.",
        )
    project: Project = project_info_getter(request.projectKey)
    other_registered: list[Path] = []
    for key, paths in project_util.get_all_project_paths().items():
        if key == request.projectKey:
            continue
        other_registered.append(paths.data_dir)
        other_registered.append(paths.model_dir)
    target = model_folder_to_delete(
        project.paths.model_dir,
        request.modelRelativePath,
        other_registered=other_registered,
        lp_system_dir=project_util.config.LP_SYSTEM_DIR,
    )
    shutil.rmtree(target)


class EnsembleMember(BaseModel):
    """Reference to a member model within an EKS ensemble."""

    id: str


class CreateEksModelRequest(BaseModel):
    """Request to create an Ensemble Kalman Smoother model from existing member models."""

    projectKey: str
    modelName: str = Field(..., min_length=1)
    members: list[EnsembleMember]
    view_names: list[str]
    smooth_param: float = 1000.0
    quantile_keep_pca: float = 50.0
    # Nonlinear projects through the camera calibration; it needs a multiview
    # project with calibration files. Single-view projects use linear.
    smoother: Literal['linear', 'nonlinear'] = 'linear'


class CreateEksModelResponse(BaseModel):
    """Response confirming that the EKS model was created."""

    ok: bool


@router.post("/app/v0/rpc/createEksModel")
def create_eks_model(
    request: CreateEksModelRequest,
    project_info_getter: ProjectInfoGetter = Depends(deps.project_info_getter),
) -> CreateEksModelResponse:
    """Create a new EKS model directory with ensemble.yaml referencing the given member models."""
    project: Project = project_info_getter(request.projectKey)
    if project.paths.model_dir is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Project model_dir is not configured.",
        )

    if request.smoother == 'nonlinear':
        if len(project.config.view_names or []) < 2:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Nonlinear EKS needs a multiview project.",
            )
        if not project_has_calibrations(Path(project.paths.data_dir)):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Nonlinear EKS needs calibration.toml or calibrations/<session>.toml.",
            )

    model_dir = Path(project.paths.model_dir / request.modelName).resolve()

    try:
        model_dir.relative_to(project.paths.model_dir)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid model name.",
        )

    if model_dir.exists():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Model already exists.",
        )

    model_dir.mkdir(parents=True, exist_ok=False)

    ensemble_data = {
        "members": [{"id": m.id} for m in request.members],
        "view_names": request.view_names,
        "smooth_param": request.smooth_param,
        "quantile_keep_pca": request.quantile_keep_pca,
        "smoother": request.smoother,
        "creation_datetime": datetime.now().isoformat(),
    }
    (model_dir / "ensemble.yaml").write_text(yaml.dump(ensemble_data, default_flow_style=False))

    return CreateEksModelResponse(ok=True)


@router.post("/app/v0/rpc/renameModel")
def rename_model(
    request: RenameModelRequest,
    project_info_getter: ProjectInfoGetter = Depends(deps.project_info_getter),
) -> None:
    """Rename (move) a model directory to a new name within the project's model dir."""
    project: Project = project_info_getter(request.projectKey)
    model_dir = project.paths.model_dir / request.modelRelativePath

    assert os.path.normpath(model_dir).startswith(
        os.path.normpath(project.paths.model_dir)
    )
    new_dir = project.paths.model_dir / request.newModelName
    shutil.move(model_dir, new_dir)
    _repoint_own_config(Path(model_dir), Path(new_dir))
    _update_references(
        Path(project.paths.model_dir),
        Path(request.modelRelativePath).as_posix(),
        Path(request.newModelName).as_posix(),
    )


def _repoint_own_config(old_dir: Path, new_dir: Path) -> None:
    """After a rename, paths in the model's own config.yaml that were inside its old folder follow it.

    For example a keypoint-subset detector's label file (``<model>/detector/detector_labels.csv``).
    """
    config_path = new_dir / "config.yaml"
    if not config_path.is_file():
        return
    try:
        config = yaml.safe_load(config_path.read_text())
    except Exception:
        logger.exception("Could not read %s after a rename", config_path)
        return
    prefixes = {os.path.normpath(str(old_dir)), os.path.normpath(str(old_dir.resolve()))}

    def moved(value):
        if isinstance(value, dict):
            return {k: moved(v) for k, v in value.items()}
        if isinstance(value, list):
            return [moved(v) for v in value]
        if isinstance(value, str):
            for prefix in prefixes:
                if value == prefix or value.startswith(prefix + os.sep):
                    return str(new_dir) + value[len(prefix):]
        return value

    updated = moved(config)
    if updated != config:
        config_path.write_text(yaml.dump(updated, default_flow_style=False, sort_keys=False))


def _update_references(model_base: Path, old: str, new: str) -> None:
    """After a rename, point EKS models and crop-and-zoom pose models at the model's new name."""
    new_dir = (model_base / new).resolve()
    for d in iter_model_dirs(model_base):
        ensemble_path = d / "ensemble.yaml"
        if ensemble_path.is_file():
            ens = yaml.safe_load(ensemble_path.read_text()) or {}
            members = ens.get("members") or []
            if any(Path(m.get("id", "")).as_posix() == old for m in members):
                ens["members"] = [
                    {**m, "id": new} if Path(m.get("id", "")).as_posix() == old else m
                    for m in members
                ]
                ensemble_path.write_text(yaml.dump(ens, default_flow_style=False))
        cz = cropzoom.read_cropzoom(d)
        if cz is None or Path(cz.detector).as_posix() != old:
            continue
        cropzoom.write_cropzoom(d, cz.model_copy(update={"detector": new}))
        config_path = d / "config.yaml"
        config = yaml.safe_load(config_path.read_text()) or {}
        if cropzoom.repoint_pose_config(config, new_dir):
            config_path.write_text(yaml.dump(config, default_flow_style=False, sort_keys=False))


_TRAIN_TERMINAL = {"COMPLETED", "FAILED", "CANCELED"}


def _tail_log_file(path: Path, offset: int) -> tuple[list[str], int]:
    """Read new bytes from a log file starting at byte offset. Returns (lines, new_offset)."""
    try:
        with open(path, "rb") as f:
            f.seek(offset)
            chunk = f.read()
        new_offset = offset + len(chunk)
        lines = [ln for ln in chunk.decode("utf-8", errors="replace").splitlines() if ln]
        return lines, new_offset
    except FileNotFoundError:
        return [], offset


def _stream_sse_sync(gen: Iterator[dict]) -> Iterator[str]:
    """Wrap a dict generator as SSE-formatted text/event-stream chunks."""
    for payload in gen:
        data = json.dumps(payload)
        yield f"data: {data}\n\n"


@router.get("/app/v0/rpc/models/{projectKey}/{modelRelativePath:path}/stream")
def stream_train_task(
    projectKey: str,
    modelRelativePath: str,
    project_info_getter: ProjectInfoGetter = Depends(deps.project_info_getter),
) -> StreamingResponse:
    """Stream training logs and status updates via SSE for a given model."""
    project: Project = project_info_getter(projectKey)
    if project.paths.model_dir is None:
        raise HTTPException(status_code=400, detail="Project model_dir is not configured.")
    model_dir = (Path(project.paths.model_dir) / modelRelativePath).resolve()
    try:
        model_dir.relative_to(project.paths.model_dir)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid model path.")
    if not model_dir.exists():
        raise HTTPException(status_code=404, detail="Model directory not found.")

    stdout_path = model_dir / "train_stdout.log"
    stderr_path = model_dir / "train_stderr.log"
    status_path = model_dir / "train_status.json"

    def poller() -> Iterator[dict]:
        """Poll log files and train_status.json, yielding SSE events until training terminates."""
        stdout_offset = 0
        stderr_offset = 0
        last_status: str | None = None

        while True:
            # Emit any new log lines
            stdout_lines, stdout_offset = _tail_log_file(stdout_path, stdout_offset)
            stderr_lines, stderr_offset = _tail_log_file(stderr_path, stderr_offset)
            all_lines = stdout_lines + [f"[stderr] {ln}" for ln in stderr_lines]
            if all_lines:
                yield {"type": "log", "lines": all_lines}

            # Emit status if it changed
            try:
                ts = TrainStatus.model_validate(json.loads(status_path.read_text()))
                if ts.status != last_status:
                    last_status = ts.status
                    yield {"type": "status", **ts.model_dump()}
            except Exception:
                pass

            if last_status in _TRAIN_TERMINAL:
                # Final drain
                stdout_lines, _ = _tail_log_file(stdout_path, stdout_offset)
                stderr_lines, _ = _tail_log_file(stderr_path, stderr_offset)
                final_lines = stdout_lines + [f"[stderr] {ln}" for ln in stderr_lines]
                if final_lines:
                    yield {"type": "log", "lines": final_lines}
                break

            time.sleep(0.2)

    return StreamingResponse(_stream_sse_sync(poller()), media_type="text/event-stream")
