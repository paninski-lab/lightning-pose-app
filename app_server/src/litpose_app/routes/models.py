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

import yaml
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from litpose_app import cropzoom, deps
from litpose_app.calibration_paths import project_has_calibrations
from litpose_app.cropzoom import CropZoomConfig
from litpose_app.datatypes import Project
from litpose_app.deps import ProjectInfoGetter
from litpose_app.inference_only import reject_inference_only
from litpose_app.pretrained_model import PRETRAINED_FILE, read_pretrained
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
    "COMPLETED",
    "FAILED",
    "CANCELED",
    "PAUSED",
    "PREPARING_CROPS",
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
    # Why LPA failed the task (for example, its crop-and-zoom detector failed).
    error: str | None = None


class CreateTrainTaskRequest(BaseModel):
    """Request to create a new training task for a named model."""

    projectKey: str
    modelName: str = Field(..., min_length=1)
    # YAML as string, but we store it verbatim; client may send object -> we will stringify if needed
    configYaml: str
    # Set for a crop-and-zoom pose model (single-view projects).
    cropzoom: CropZoomConfig | None = None


class CreateTrainTaskResponse(BaseModel):
    """Response confirming that the training task was created."""

    ok: bool


class ModelListResponseEntry(BaseModel):
    """Metadata for one model entry returned by listModels."""

    model_name: str
    model_relative_path: str
    model_kind: Literal['normal', 'eks', 'pretrained'] = 'normal'
    config: dict | None
    ensemble_config: dict | None = None
    cropzoom_config: dict | None = None
    status: TrainStatus | None = None
    # For model_kind 'pretrained': the published model it runs (mightymouse-v14-base).
    pretrained_name: str | None = None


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
    reject_inference_only(project, "trains no models")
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

    if request.cropzoom is not None:
        _check_cropzoom(project, request.cropzoom, yaml.safe_load(request.configYaml) or {})

    model_dir.mkdir(parents=True, exist_ok=False)

    # Save config.yaml
    (model_dir / "config.yaml").write_text(request.configYaml)
    if request.cropzoom is not None:
        cropzoom.write_cropzoom(model_dir, request.cropzoom)

    # Create initial train_status.json
    status_path = model_dir / "train_status.json"
    status_json = TrainStatus(status="PENDING").model_dump()
    status_path.write_text(json.dumps(status_json, indent=2))

    # Prepare stdout/stderr files for future training
    (model_dir / "train_stdout.log").touch(exist_ok=True)
    (model_dir / "train_stderr.log").touch(exist_ok=True)

    return CreateTrainTaskResponse(ok=True)


def _check_cropzoom(project: Project, cz: CropZoomConfig, config: dict) -> None:
    """Refuse a crop-and-zoom setting LP or v1 can't train: 400, or 409 for a second box setting."""
    model_base = Path(project.paths.model_dir)
    det_dir = model_base / cz.detector
    model = config.get("model") or {}
    problem = None
    if project.config.view_names:
        problem = "Crop and zoom is for single-view projects."
    elif not (det_dir / "config.yaml").is_file() or cz.detector in ("", ".", ".."):
        problem = f"Detector model '{cz.detector}' was not found."
    elif cropzoom.read_status(det_dir) in ("FAILED", "CANCELED", None):
        problem = f"Detector model '{cz.detector}' can't be used: it has not trained."
    elif (det_dir / cropzoom.CROPZOOM_FILE).exists():
        problem = "A crop-and-zoom model can't be a detector."
    elif _is_context((yaml.safe_load((det_dir / "config.yaml").read_text()) or {}).get("model")):
        problem = "A context model can't be a detector."
    elif _is_context(model) or model.get("losses_to_use"):
        problem = "A crop-and-zoom pose model must be supervised (no context, no unsupervised losses)."
    if problem:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=problem)
    for other, theirs in cropzoom.cropzoom_models(model_base):
        if (
            theirs.detector == cz.detector
            and cropzoom.read_status(other) not in ("FAILED", "CANCELED")  # holds no box
            and not theirs.same_box(cz)
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Detector '{cz.detector}' already makes crops for '{other.name}'; "
                "use the same box setting.",
            )


def _is_context(model: dict | None) -> bool:
    return str((model or {}).get("model_type", "")).endswith("_mhcrnn")


class SuggestCropSizeRequest(BaseModel):
    """The labels and anchors to size a fixed crop from; cropSize asks for that size's coverage."""

    projectKey: str
    csvFile: str
    anchorKeypoints: list[str] = []
    cropSize: int | None = None


class SuggestCropSizeResponse(BaseModel):
    suggested_crop_size: int | None
    # Each keypoint's share of its labels inside the crop.
    coverage: dict[str, float]


@router.post("/app/v0/rpc/suggestCropSize")
def suggest_crop_size(
    request: SuggestCropSizeRequest,
    project_info_getter: ProjectInfoGetter = Depends(deps.project_info_getter),
) -> SuggestCropSizeResponse:
    """A fixed crop size from the project labels (see ``cropzoom.suggest_crop_size``)."""
    project: Project = project_info_getter(request.projectKey)
    data_dir = Path(project.paths.data_dir)
    labels = cropzoom.read_labels(data_dir / request.csvFile)
    if labels.empty:
        return SuggestCropSizeResponse(suggested_crop_size=None, coverage={})
    hw = cropzoom.frame_hw(data_dir, labels.index[0])
    size, coverage = cropzoom.suggest_crop_size(labels, request.anchorKeypoints, hw, request.cropSize)
    return SuggestCropSizeResponse(suggested_crop_size=size, coverage=coverage)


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
        if m.config is None and m.model_kind == 'normal':
            models.extend(
                read_models_l1_from_base(model_dir, model_dir / m.model_relative_path)
            )

    models = [m for m in models if m.config is not None or m.model_kind != 'normal']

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
        cropzoom_config = None
        model_kind: Literal['normal', 'eks', 'pretrained'] = 'normal'
        status = None
        pretrained_name = read_pretrained(child_path)

        if pretrained_name is not None:
            model_kind = 'pretrained'
        elif ensemble_path.is_file():
            model_kind = 'eks'
            try:
                content = ensemble_path.read_text()
                ensemble_config = yaml.safe_load(content)
            except Exception:
                logger.exception("Failed to read ensemble.yaml for %s", child_path)
        elif config_path.is_file():
            if (child_path / cropzoom.CROPZOOM_FILE).is_file():
                cropzoom_config = yaml.safe_load((child_path / cropzoom.CROPZOOM_FILE).read_text())
            try:
                content = config_path.read_text()
                config = yaml.safe_load(content)
            except Exception:
                logger.exception("Failed to read config.yaml for %s", child_path)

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
            status=status,
            pretrained_name=pretrained_name,
        )

    paths = sorted([p for p in iter_base.iterdir() if p.is_dir()])
    models = [read_model_config(p) for p in paths]

    return models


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
    reject_inference_only(project, "has no EKS models")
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

    for m in request.members:
        member_dir = project.paths.model_dir / m.id
        if read_pretrained(member_dir) is not None or (member_dir / "ensemble.yaml").exists():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{m.id} can't be an EKS member: only trained models can.",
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
    # A crop-and-zoom model, even one whose cropzoom.yaml can't be read, or a detector of one.
    is_cropzoom = (Path(model_dir) / cropzoom.CROPZOOM_FILE).is_file()
    if is_cropzoom or any(
        cz.detector == request.modelRelativePath
        for _, cz in cropzoom.cropzoom_models(Path(project.paths.model_dir))
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Crop-and-zoom models and their detectors can't be renamed: "
            "LP keeps their paths. Create a new model instead.",
        )
    # Its folder is named for the published model: the Pre-trained panel finds it there.
    if (Path(model_dir) / PRETRAINED_FILE).is_file():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Pre-trained models can't be renamed: their folder is named for the "
            "published model.",
        )
    shutil.move(model_dir, project.paths.model_dir / request.newModelName)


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
