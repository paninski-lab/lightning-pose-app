"""RPC endpoints for project lifecycle: create, register, list, update, and delete projects."""

from __future__ import annotations

import logging
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import pandas as pd
import yaml
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ValidationError

from litpose_app import deps
from litpose_app.config import Config
from litpose_app.datatypes import ProjectConfig, ProjectPaths
from litpose_app.deps import (
    ApplicationError,
    ProjectInfoGetter,
)
from litpose_app.ignored_video_dirs import (
    ignored_video_dirs,
    remember_ignored_video_dirs,
)
from litpose_app.migrations import run_migrations_for_project
from litpose_app.paths.project_videos import iter_project_mp4s
from litpose_app.pretrained_families import FAMILIES
from litpose_app.project import ProjectUtil
from litpose_app.project_deletion import paths_to_delete, reject_forbidden_project_paths
from litpose_app.rootconfig import RootConfig
from litpose_app.routes import pretrained
from litpose_app.routes.configs import write_project_default_config
from litpose_app.routes.models import read_models_l1_from_base
from litpose_app.routes.validate_files import _label_header_messages, label_csv_rels
from litpose_app.session_view import (
    session_of,
    split_session_view,
    view_underscore_message,
    views_with_underscore,
)
from litpose_app.skeleton import skeleton_problems
from litpose_app.utils.fix_empty_first_row import fix_empty_first_row

logger = logging.getLogger(__name__)

router = APIRouter()


class ProjectInfo(BaseModel):
    """Class to hold information about the project"""

    data_dir: Path | None = None
    model_dir: Path | None = None
    views: list[str] | None = None
    keypoint_names: list[str] | None = None
    # Raw project.yaml value. None means the key is absent.
    skeleton: Any = None
    # videos* folders left on disk but skipped by the app.
    ignored_video_dirs: list[str] = []
    # An inference-only project's pre-trained family (project.yaml ``pretrained``). Read only:
    # set when the project is created, never changed.
    pretrained: str | None = None


class LabelFileStats(BaseModel):
    """Frame counts for a single label CSV file (labeled and unlabeled combined)."""

    name: str
    total_frames: int
    labeled_frames: int


class ProjectStats(BaseModel):
    """Aggregated stats for a project: sessions, label files, models, and keypoints."""

    session_count: int
    label_file_count: int
    label_files_stats: list[LabelFileStats]
    labeled_frames_count: int | None = None
    keypoint_names: list[str]
    view_names: list[str]
    model_count: int
    error: str | None = None
    # An inference-only project's pre-trained family.
    pretrained: str | None = None
    # Its title (Mighty Mouse), for the project card.
    pretrained_title: str | None = None


class ListProjectItem(BaseModel):
    """One project entry in the listProjects response."""

    project_key: str
    data_dir: Path
    model_dir: Path | None = None
    stats: ProjectStats | None = None


class ListProjectInfoResponse(BaseModel):
    """Response from listProjects: the full list of registered projects."""

    projects: list[ListProjectItem]


class GetProjectInfoRequest(BaseModel):
    """Request to fetch config and path info for a single project."""

    projectKey: str


class GetProjectInfoResponse(BaseModel):
    """Response containing project config; projectInfo is None if not yet initialized."""

    projectInfo: ProjectInfo | None  # None if project info not yet initialized


class UpdateProjectPathsRequest(BaseModel):
    """Request to update the data_dir/model_dir of an existing project in projects.toml."""

    projectKey: str
    data_dir: Path
    model_dir: Path | None = None


class SetIgnoredVideoDirsRequest(BaseModel):
    """videos* folders to leave on disk but skip in the app."""

    projectKey: str
    ignored: list[str]


class UpdateProjectConfigRequest(BaseModel):
    """Request to update a project's project.yaml metadata (keypoints, views, etc.)."""

    projectKey: str

    # Exclude data_dir and model_dir from the request, they are not relevant.
    projectInfo: ProjectInfo


class CreateNewProjectRequest(BaseModel):
    """Request to create a brand-new project directory and register it in projects.toml."""

    projectKey: str
    data_dir: Path
    model_dir: Path | None = None
    # Additional configuration to write into project.yaml (now required)
    projectInfo: ProjectInfo
    # An inference-only project: the published model to add first (mightymouse-v14-base).
    # Its family sets the keypoints and single view, and is recorded in project.yaml.
    pretrainedModel: str | None = None
    # The user confirmed the family's licence in this request.
    acceptLicense: bool = False


class RegisterExistingProjectRequest(BaseModel):
    """Request to register an existing project directory into projects.toml."""

    projectKey: str
    data_dir: Path
    model_dir: Path | None = None


class DeleteProjectRequest(BaseModel):
    """Request to unregister a project, optionally deleting its files from disk."""

    projectKey: str
    removeFiles: bool = False
    # Must match projectKey when removeFiles is true. The home-page dialog
    # asks the user to type the project name before sending this.
    confirmProjectKey: str | None = None


def _reject_invalid_skeleton(skeleton: Any, keypoint_names: list[str] | None) -> None:
    """Refuse a save that would write an invalid skeleton. Load stays permissive."""
    problems = skeleton_problems(skeleton, keypoint_names)
    if problems:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=" ".join(problems),
        )


def _reject_underscore_view(view_names: list[str] | None) -> None:
    """Refuse a new project whose view names contain ``_``. Existing projects only get a warning."""
    names = views_with_underscore([n.strip() for n in view_names or [] if n])
    if names:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=view_underscore_message(names),
        )


def _reject_pretrained_changes(info: ProjectInfo, existing: ProjectConfig) -> None:
    """``pretrained`` is set only when a project is created and never changed (an
    inference-only project can't become a regular one, nor the reverse). An inference-only
    project's keypoints and views come from its family and can't be edited."""
    if "pretrained" in info.model_fields_set and info.pretrained != existing.pretrained:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Whether a project is inference only is set when it is created.",
        )
    if existing.pretrained is None:
        return
    if info.keypoint_names is not None and info.keypoint_names != existing.keypoint_names:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="An inference-only project's keypoints come from its pre-trained model "
            "and can't be changed.",
        )
    if info.views is not None and info.views != existing.view_names:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="An inference-only project's views come from its pre-trained model "
            "and can't be changed.",
        )


def _reject_single_view(view_names: list[str] | None) -> None:
    """Refuse a save with exactly one camera view. Empty means single-view. Load stays permissive."""
    if view_names is None:
        return
    names = [name.strip() for name in view_names if name and name.strip()]
    if len(names) == 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "A multiview project needs at least two camera views. "
                "Leave views empty for a single-view project."
            ),
        )


def _get_label_file_stats(csv_path: Path) -> LabelFileStats | None:
    """Return frame counts for csv_path by reading the CSV and its unlabeled sidecar."""
    try:
        # We need the full data to count labeled vs unlabeled
        df = pd.read_csv(csv_path, header=[0, 1, 2])
        df = fix_empty_first_row(df)
        labeled_frames = len(df)

        # Count frames in the unlabeled sidecar
        unlabeled_sidecar = csv_path.with_suffix(".unlabeled.jsonl")
        unlabeled_frames = 0
        if unlabeled_sidecar.exists():
            try:
                with open(unlabeled_sidecar) as f:
                    # Count non-empty lines
                    unlabeled_frames = sum(1 for line in f if line.strip())
            except Exception as e:
                logger.warning(f"Error reading sidecar {unlabeled_sidecar}: {e}")

        return LabelFileStats(
            name=csv_path.name,
            total_frames=labeled_frames + unlabeled_frames,
            labeled_frames=labeled_frames,
        )
    except Exception as e:
        logger.warning(f"Error getting stats for {csv_path}: {e}")
        return None


def _family_title(family_id: str | None) -> str | None:
    family = FAMILIES.get(family_id) if family_id else None
    return family.title if family else family_id


def _fetch_all_stats(
    project_key: str,
    project_util: ProjectUtil,
    project_info_getter: ProjectInfoGetter,
    label_csv_scope: str,
) -> ProjectStats:
    """Collect sessions, label files, and model counts for project_key, returning a ProjectStats."""
    try:
        project = project_info_getter(project_key)
    except ApplicationError as e:
        return ProjectStats(
            session_count=0,
            label_file_count=0,
            label_files_stats=[],
            keypoint_names=[],
            view_names=[],
            model_count=0,
            error=str(e),
        )
    except Exception as e:
        return ProjectStats(
            session_count=0,
            label_file_count=0,
            label_files_stats=[],
            keypoint_names=[],
            view_names=[],
            model_count=0,
            error=f"Unexpected error loading project: {e}",
        )

    data_dir = project.paths.data_dir
    model_dir = project.paths.model_dir
    views = project.config.view_names
    keypoints = project.config.keypoint_names

    try:
        # 1. Sessions
        mp4_paths = list(
            iter_project_mp4s(data_dir, ignored_video_dirs(project_key))
        )
        # Videos of one session differ only in the view after the last "_".
        session_keys = {session_of(Path(p).stem, views) for p in mp4_paths}

        # 2. Label files
        valid_label_files = []
        for rel in label_csv_rels(data_dir, model_dir, label_csv_scope):
            issue, _warning = _label_header_messages(data_dir / rel)
            if issue is None:
                valid_label_files.append(data_dir / rel)

        label_files_stats_raw = []
        with ThreadPoolExecutor() as executor:
            futures = [
                executor.submit(_get_label_file_stats, p) for p in valid_label_files
            ]
            for f in as_completed(futures):
                res = f.result()
                if res:
                    label_files_stats_raw.append(res)

        # Group label files by name (stripping view names)
        grouped_stats: dict[str, LabelFileStats] = {}
        for s in label_files_stats_raw:
            name = s.name
            parts = split_session_view(Path(name).stem, views)
            if parts is not None:
                name = f"{parts[0]}_*{Path(name).suffix}"
            if name not in grouped_stats:
                grouped_stats[name] = LabelFileStats(
                    name=name,
                    total_frames=s.total_frames,
                    labeled_frames=s.labeled_frames,
                )
            else:
                # If they are different, we might want to warn or just take the max/min.
                # Usually they should be the same.
                existing = grouped_stats[name]
                grouped_stats[name] = LabelFileStats(
                    name=name,
                    total_frames=max(existing.total_frames, s.total_frames),
                    labeled_frames=max(existing.labeled_frames, s.labeled_frames),
                )

        # Find main label file stats (CollectedData_*.csv or CollectedData.csv)
        main_label_frames = None
        # Try exact matches first
        for target in ["CollectedData_*.csv", "CollectedData.csv"]:
            if target in grouped_stats:
                main_label_frames = grouped_stats[target].labeled_frames
                break

        # 3. Models
        model_count = 0
        if model_dir and model_dir.exists():
            models = read_models_l1_from_base(model_dir, model_dir)
            # Trained models with a config, plus EKS and ready-made models (as in listModels)
            model_count = len(
                [m for m in models if m.config is not None or m.model_kind != "normal"]
            )

        return ProjectStats(
            session_count=len(session_keys),
            label_file_count=len(grouped_stats),
            label_files_stats=list(grouped_stats.values()),
            # An inference-only project has nothing to label.
            labeled_frames_count=None if project.config.pretrained else main_label_frames,
            keypoint_names=keypoints,
            view_names=views,
            model_count=model_count,
            pretrained=project.config.pretrained,
            pretrained_title=_family_title(project.config.pretrained),
        )
    except Exception as e:
        logger.exception("Error fetching stats for project %s", project_key)
        return ProjectStats(
            session_count=0,
            label_file_count=0,
            label_files_stats=[],
            keypoint_names=keypoints,
            view_names=views,
            model_count=0,
            error=f"Error fetching stats: {e}",
        )


@router.post("/app/v0/rpc/listProjects")
def list_projects(
    project_util: ProjectUtil = Depends(deps.project_util),
    project_info_getter: ProjectInfoGetter = Depends(deps.project_info_getter),
    config: Config = Depends(deps.config),
) -> ListProjectInfoResponse:
    """Lists all projects known to the server (from projects.toml).

    Returns a list of project entries with their data and model directories.
    No request payload is required.
    """
    projects_list: list[ListProjectItem] = []
    try:
        all_paths = project_util.get_all_project_paths()

        # Fetch stats in parallel for all projects
        with ThreadPoolExecutor() as executor:
            future_to_key = {
                executor.submit(
                    _fetch_all_stats,
                    key,
                    project_util,
                    project_info_getter,
                    config.LABEL_CSV_SCOPE,
                ): key
                for key in all_paths.keys()
            }

            for future in as_completed(future_to_key):
                key = future_to_key[future]
                paths = all_paths[key]
                try:
                    stats = future.result()
                    projects_list.append(
                        ListProjectItem(
                            project_key=key,
                            data_dir=paths.data_dir,
                            model_dir=paths.model_dir,
                            stats=stats,
                        )
                    )
                except Exception as e:
                    logger.exception("Failed to fetch stats for project %s: %s", key, e)
                    projects_list.append(
                        ListProjectItem(
                            project_key=key,
                            data_dir=paths.data_dir,
                            model_dir=paths.model_dir,
                            stats=None,
                        )
                    )
    except Exception as e:
        logger.exception("Failed to list projects: %s", e)
        return ListProjectInfoResponse(projects=[])

    # Sort projects by key for stable UI
    projects_list.sort(key=lambda x: x.project_key)
    return ListProjectInfoResponse(projects=projects_list)


@router.post("/app/v0/rpc/getProjectInfo")
def get_project_info(
    request: GetProjectInfoRequest,
    project_info_getter: ProjectInfoGetter = Depends(deps.project_info_getter),
) -> GetProjectInfoResponse:
    """Return merged path and config info for a single project."""
    project = project_info_getter(request.projectKey)

    try:

        # Merge data from ProjectConfig and ProjectPath
        merged = {
            **project.config.model_dump(),
            **project.paths.model_dump(),
            "views": project.config.model_dump()[
                "view_names"
            ],  # Rename view_names to views
            "ignored_video_dirs": ignored_video_dirs(request.projectKey),
        }
        del merged["view_names"]

        project_info = ProjectInfo.model_validate(merged)

    except ValidationError as e:
        raise ApplicationError(f"project.yaml was invalid. {e}")

    return GetProjectInfoResponse(projectInfo=project_info)


@router.post("/app/v0/rpc/UpdateProjectPaths")
def update_project_paths_rpc(
    request: UpdateProjectPathsRequest,
    project_util: ProjectUtil = Depends(deps.project_util),
) -> None:
    """Update data_dir/model_dir for an existing project, running migrations before saving."""
    pp_dict = {"data_dir": request.data_dir}
    if request.model_dir is not None:
        pp_dict["model_dir"] = request.model_dir
    pp = ProjectPaths.model_validate(pp_dict)
    reject_forbidden_project_paths(
        pp.data_dir,
        pp.model_dir,
        lp_system_dir=project_util.config.LP_SYSTEM_DIR,
    )
    run_migrations_for_project(pp)
    project_util.update_project_paths(project_key=request.projectKey, projectpaths=pp)
    return None


@router.post("/app/v0/rpc/setIgnoredVideoDirs")
def set_ignored_video_dirs(
    request: SetIgnoredVideoDirsRequest,
    project_info_getter: ProjectInfoGetter = Depends(deps.project_info_getter),
) -> None:
    """Remember which videos* folders this project skips until the app stops."""
    project = project_info_getter(request.projectKey)
    data_dir = project.paths.data_dir.resolve()
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in request.ignored:
        name = raw.strip()
        if not name or name in {".", ".."} or "/" in name or "\\" in name:
            raise HTTPException(status_code=400, detail="Enter a folder name, not a path.")
        if not name.startswith("videos"):
            raise HTTPException(
                status_code=400, detail="Folder name must start with videos."
            )
        folder = (data_dir / name).resolve()
        if folder.parent != data_dir or not folder.is_dir():
            raise HTTPException(
                status_code=400,
                detail=f"{name} is not a videos folder in the data directory.",
            )
        if name not in seen:
            seen.add(name)
            cleaned.append(name)
    remember_ignored_video_dirs(request.projectKey, cleaned)


@router.post("/app/v0/rpc/RegisterExistingProject")
def register_existing_project(
    request: RegisterExistingProjectRequest,
    project_util: ProjectUtil = Depends(deps.project_util),
) -> None:
    """
    Registers an existing project directory into projects.toml.
    """
    pp_dict = {"data_dir": request.data_dir}
    if request.model_dir is not None:
        pp_dict["model_dir"] = request.model_dir
    pp = ProjectPaths.model_validate(pp_dict)
    reject_forbidden_project_paths(
        pp.data_dir,
        pp.model_dir,
        lp_system_dir=project_util.config.LP_SYSTEM_DIR,
    )
    run_migrations_for_project(pp)
    project_util.update_project_paths(project_key=request.projectKey, projectpaths=pp)
    return None


@router.post("/app/v0/rpc/UpdateProjectConfig")
def update_project_config(
    request: UpdateProjectConfigRequest,
    project_util: ProjectUtil = Depends(deps.project_util),
    project_info_getter: ProjectInfoGetter = Depends(deps.project_info_getter),
) -> None:
    """
    Updates the project's project.yaml in the model directory (data_dir) using patch semantics.
    """
    existing_project = project_info_getter(request.projectKey)
    _reject_pretrained_changes(request.projectInfo, existing_project.config)

    requested_skeleton = request.projectInfo.model_dump(
        mode="json", exclude_unset=True, exclude={"data_dir", "model_dir", "ignored_video_dirs", "pretrained"}
    )
    if "views" in requested_skeleton:
        _reject_single_view(requested_skeleton["views"])
    if "skeleton" in requested_skeleton:
        names = requested_skeleton.get("keypoint_names")
        if names is None:
            names = existing_project.config.keypoint_names
        _reject_invalid_skeleton(requested_skeleton["skeleton"], names)

    # 1. Validate: If changing both paths and metadata, ensure target project.yaml exists
    # to avoid partial failure (updating projects.toml but failing to update project.yaml).
    requested_data_dir = request.projectInfo.data_dir
    requested_model_dir = request.projectInfo.model_dir
    path_changed = (
        requested_data_dir is not None
        and requested_data_dir != existing_project.paths.data_dir
    ) or (
        requested_model_dir is not None
        and requested_model_dir != existing_project.paths.model_dir
    )

    metadata_to_update = request.projectInfo.model_dump(
        mode="json", exclude_none=True, exclude={"data_dir", "model_dir", "ignored_video_dirs", "pretrained"}
    )
    metadata_changed = len(metadata_to_update) > 0

    if path_changed and metadata_changed:
        target_data_dir = requested_data_dir or existing_project.paths.data_dir
        project_yaml_path = project_util.get_project_yaml_path(target_data_dir)
        if not project_yaml_path.exists():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Project configuration file not found at {project_yaml_path}. "
                "Cannot update metadata while changing project paths if the target "
                "config file does not exist.",
            )

    # 2. Update project paths if changed and get the target data/model dirs
    target_data_dir, target_model_dir = _update_paths_if_changed(
        project_key=request.projectKey,
        existing_paths=existing_project.paths,
        requested_data_dir=request.projectInfo.data_dir,
        requested_model_dir=request.projectInfo.model_dir,
        project_util=project_util,
    )

    # Merge request settings with saved project settings (excluding path fields)
    project_yaml_dict = request.projectInfo.model_dump(
        mode="json", exclude_none=True, exclude={"data_dir", "model_dir", "ignored_video_dirs", "pretrained"}
    )
    # Rename views to view_names
    if "views" in project_yaml_dict:
        project_yaml_dict["view_names"] = project_yaml_dict["views"]
        del project_yaml_dict["views"]

    # Save merged config to the target data_dir (which may have changed)
    project_yaml_path = project_util.get_project_yaml_path(target_data_dir)
    new_yaml_dict = {
        # Dump without generating default values
        **existing_project.config.model_dump(exclude_unset=True),
        **project_yaml_dict,
    }

    # Load existing YAML (if present) to compare contents
    existing_yaml_dict: dict | None = None
    try:
        if project_yaml_path.exists():
            with open(project_yaml_path) as f:
                existing_yaml_dict = yaml.safe_load(f) or {}
    except Exception as e:
        # If we cannot read/parse, force a rewrite to ensure correctness
        logger.warning(
            "Failed to read existing project.yaml at %s: %s; will rewrite.",
            project_yaml_path,
            e,
        )
        existing_yaml_dict = None

    if existing_yaml_dict != new_yaml_dict:
        with open(project_yaml_path, "w") as f:
            yaml.safe_dump(new_yaml_dict, f)
        logger.info("project.yaml updated at %s", project_yaml_path)
    else:
        logger.info("project.yaml unchanged; skipping write at %s", project_yaml_path)

    return None


def _update_paths_if_changed(
    *,
    project_key: str,
    existing_paths: ProjectPaths,
    requested_data_dir: Path | None,
    requested_model_dir: Path | None,
    project_util: ProjectUtil,
) -> tuple[Path, Path | None]:
    """Update projects.toml if paths changed and return target paths.

    - Starts from the existing paths.
    - If the request provides new values that differ, updates projects.toml via
      ProjectUtil and returns the updated targets.
    """

    target_data_dir: Path = existing_paths.data_dir
    target_model_dir: Path | None = existing_paths.model_dir

    changed_paths = False

    if requested_data_dir is not None and requested_data_dir != target_data_dir:
        target_data_dir = requested_data_dir
        changed_paths = True

    if requested_model_dir is not None and requested_model_dir != target_model_dir:
        target_model_dir = requested_model_dir
        changed_paths = True

    if changed_paths:
        pp_dict: dict[str, Path] = {"data_dir": target_data_dir}
        # Only persist model_dir if it was explicitly requested in the payload.
        # This mirrors prior behavior of omitting model_dir unless provided.
        if requested_model_dir is not None:
            pp_dict["model_dir"] = target_model_dir
        pp = ProjectPaths.model_validate(pp_dict)
        reject_forbidden_project_paths(
            pp.data_dir,
            pp.model_dir,
            lp_system_dir=project_util.config.LP_SYSTEM_DIR,
        )
        project_util.update_project_paths(project_key=project_key, projectpaths=pp)

    return target_data_dir, target_model_dir


def _reject_pretrained_project_info(info: ProjectInfo, family) -> None:
    """An inference-only project's keypoints and views are its family's. The dialog sends
    them (or none); anything else is a mistake, not something to save."""
    if info.keypoint_names and tuple(info.keypoint_names) != family.keypoint_names:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"An inference-only {family.title} project uses {family.title}'s keypoints.",
        )
    if family.single_view and info.views:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"An inference-only {family.title} project is single view.",
        )


@router.post("/app/v0/rpc/CreateNewProject")
def create_new_project(
    request: CreateNewProjectRequest,
    project_util: ProjectUtil = Depends(deps.project_util),
    root_config: RootConfig = Depends(deps.root_config),
) -> None:
    """
    Creates a new project directory structure and initializes project.yaml with schema_version 1.
    Adds the project paths to projects.toml.
    """
    _reject_single_view(request.projectInfo.views)
    _reject_underscore_view(request.projectInfo.views)
    if request.projectInfo.pretrained is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Name the pre-trained model in pretrainedModel.",
        )
    family = None
    if request.pretrainedModel is not None:
        family = pretrained.check_offered(request.pretrainedModel)
        _reject_pretrained_project_info(request.projectInfo, family)
    # Update projects.toml first
    pp_dict = {"data_dir": request.data_dir}
    if request.model_dir is not None:
        pp_dict["model_dir"] = request.model_dir
    pp = ProjectPaths.model_validate(pp_dict)
    reject_forbidden_project_paths(
        pp.data_dir,
        pp.model_dir,
        lp_system_dir=project_util.config.LP_SYSTEM_DIR,
    )

    data_dir = pp.data_dir
    model_dir = pp.model_dir

    project_yaml_path = project_util.get_project_yaml_path(data_dir)
    if project_yaml_path.exists():
        # Checked before anything is written (the licence, the folders).
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"{project_yaml_path} already exists. Use Add Existing for that folder.",
        )
    if family is not None:
        # Also before anything is written, so a refused create leaves no project behind.
        pretrained.check_folder_free(model_dir, request.pretrainedModel)
        pretrained.require_license(root_config, family, request.acceptLicense)

    data_dir.mkdir(parents=True, exist_ok=True)
    # The project's own base model config, which the Create Model dialog reads.
    # An existing one (for example in an LP project folder) is kept as it is.
    # An inference-only project trains nothing, so it has none.
    if family is None:
        try:
            write_project_default_config(
                data_dir, multiview=len(request.projectInfo.views or []) > 1
            )
        except FileExistsError:
            pass

    # Build initial YAML contents
    new_yaml: dict = {"schema_version": 1}

    # Merge required projectInfo fields
    info_dict = request.projectInfo.model_dump(
        mode="json", exclude_none=True, exclude={"data_dir", "model_dir", "ignored_video_dirs", "pretrained"}
    )
    if "views" in info_dict:
        info_dict["view_names"] = info_dict["views"]
        del info_dict["views"]
    if "skeleton" in info_dict:
        _reject_invalid_skeleton(info_dict["skeleton"], info_dict.get("keypoint_names"))
    new_yaml.update(info_dict)
    if family is not None:
        new_yaml["pretrained"] = family.id
        new_yaml["keypoint_names"] = list(family.keypoint_names)
        new_yaml["view_names"] = []

    with open(project_yaml_path, "x") as f:
        yaml.safe_dump(new_yaml, f)

    model_dir.mkdir(parents=True, exist_ok=True)
    if family is not None:
        pretrained.add_to_project(model_dir, request.pretrainedModel)

    project_util.update_project_paths(project_key=request.projectKey, projectpaths=pp)

    if family is not None:
        pretrained.start_download_unless_cached(request.pretrainedModel, request.projectKey)

    return None


@router.post("/app/v0/rpc/deleteProject")
def delete_project(
    request: DeleteProjectRequest,
    project_util: ProjectUtil = Depends(deps.project_util),
) -> None:
    """Unregister a project from projects.toml, optionally removing its files from disk."""
    all_paths = project_util.get_all_project_paths()
    paths = all_paths.get(request.projectKey)
    if paths is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{request.projectKey}' not found.",
        )

    if request.removeFiles:
        if request.confirmProjectKey != request.projectKey:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "Type the project name exactly to permanently delete this project's files."
                ),
            )
        other_registered: list[Path] = []
        for key, other in all_paths.items():
            if key == request.projectKey:
                continue
            other_registered.append(other.data_dir)
            other_registered.append(other.model_dir)
        for directory in paths_to_delete(
            paths.data_dir,
            paths.model_dir,
            other_registered=other_registered,
            lp_system_dir=project_util.config.LP_SYSTEM_DIR,
        ):
            shutil.rmtree(directory)

    project_util.update_project_paths(request.projectKey, None)
