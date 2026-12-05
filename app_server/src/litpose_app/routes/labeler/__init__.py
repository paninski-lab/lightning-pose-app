"""Labeler route package: frame labeling, bundle adjustment, autolabeling, and calibration."""

from __future__ import annotations

from pathlib import Path

from ...calibration_paths import project_calibration_path, session_calibration_path
from ...datatypes import Project


def get_session_level_calibration_path(session_key: str, project: Project) -> Path:
    """Return the expected path for the session-level calibration TOML file."""
    return session_calibration_path(project.paths.data_dir, session_key)


def find_calibration_file(session_key: str, project: Project) -> None | Path:
    """Return the session calibration if it exists, else the project calibration, as LP does."""
    session_level_path = get_session_level_calibration_path(session_key, project)
    if session_level_path.is_file():
        return session_level_path

    project_path = project_calibration_path(project.paths.data_dir)
    if project_path.is_file():
        return project_path

    return None


from fastapi import APIRouter

from . import bundle_adjust as _bundle_adjust
from . import count_labeled_frames as _count_labeled_frames
from . import find_label_files as _find_label_files
from . import multiview_autolabel as _multiview_autolabel
from . import save_mvframe as _save_mvframe
from . import sort_label_file as _sort_label_file

# Sub-route modules within the labeler package

# Aggregate router for labeler endpoints
router = APIRouter()

# Mount sub-routers
router.include_router(_save_mvframe.router)
router.include_router(_multiview_autolabel.router)
router.include_router(_find_label_files.router)
router.include_router(_bundle_adjust.router)
router.include_router(_count_labeled_frames.router)
router.include_router(_sort_label_file.router)
