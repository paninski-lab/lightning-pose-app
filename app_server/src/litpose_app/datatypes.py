"""Core Pydantic data models shared across the backend."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ProjectConfig(BaseModel):
    """A project's ``project.yaml``.

    Keys this version doesn't know are kept (``extra="allow"``), so saving Settings in this
    app never drops what a newer app wrote there.
    """

    model_config = ConfigDict(extra="allow")

    view_names: list[str] = []
    keypoint_names: list[str] = []
    # Raw YAML value. A strict pair type would reject the whole project file
    # when a hand-edited skeleton is invalid, so validity is checked separately.
    skeleton: Any = None
    schema_version: int = 0
    # An inference-only project: the pre-trained family it runs (``pretrained_families``).
    # Absent for a regular project. An inference-only project has no Labeler and no
    # training, and can't be turned into a regular one.
    pretrained: str | None = None


class ProjectPaths(BaseModel):
    """Filesystem paths for a project's data and model directories."""

    data_dir: Path
    # Rather than passing None for omitted user value, you must omit the key
    # This allows serialization via
    model_dir: Path = Field(default_factory=lambda data: data["data_dir"] / "models")


class Project(BaseModel):
    """A fully resolved project combining its registry key, paths, and config."""

    project_key: str

    paths: ProjectPaths
    config: ProjectConfig
