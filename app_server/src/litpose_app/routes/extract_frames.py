"""RPC endpoint for frame extraction: selects and exports frames from project videos."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from litpose_app.config import Config

from .. import deps, jobs
from ..datatypes import Project
from ..deps import ProjectInfoGetter
from ..inference_only import reject_inference_only
from ..session_view import session_of
from ..tasks.extract_frames import (
    ExtractedFrameConflict,
    LabelFileView,
    ManualMethodOptions,
    MVLabelFile,
    RandomMethodOptions,
    Session,
    conflict_detail,
    conflicting_frame_paths,
    extract_frames_task,
    session_view_message,
)

logger = logging.getLogger(__name__)
router = APIRouter()
_lock = asyncio.Lock()


class LabelFileCreationRequest(BaseModel):
    """
    Request to create label file
    if it does not exist.
    """

    labelFileTemplate: str
    """Multiview projects filenames should contain a
    star to represent view name."""


class ExtractFramesRequest(BaseModel):
    """Request to extract frames from a session's videos into the project's labeled-data dir."""

    projectKey: str
    labelFileCreationRequest: LabelFileCreationRequest | None = None
    session: Session

    labelFile: MVLabelFile | None = None
    """
    Client sets None when labelFileCreationRequest is present.
    Internally it will be populated once the labelFileCreationRequest is processed.
    """

    # "manual" or "random"
    method: str

    # This field is applicable and required for the random method
    options: RandomMethodOptions | None = None
    # This field is applicable and required for the manual method
    manualFrameOptions: ManualMethodOptions | None = None


@router.post("/app/v0/rpc/extractFrames")
async def extract_frames(
    request: ExtractFramesRequest,
    config: Config = Depends(deps.config),
    project_info_getter: ProjectInfoGetter = Depends(deps.project_info_getter),
) -> str:
    """Run frame extraction for the given session, creating label files if requested."""
    async with _lock:
        project: Project = project_info_getter(request.projectKey)
        reject_inference_only(project, "has no frames to label")
        view_problem = session_view_message(request.session, project)
        if view_problem:
            raise HTTPException(status_code=422, detail=view_problem)

        def on_progress(x: str) -> None:
            """Log a progress message from the extraction task."""
            logger.info(f"extractFrames progress: {x}")

        if request.labelFileCreationRequest is not None:
            assert request.labelFile is None
            mvlabelfile = await run_in_threadpool(
                init_label_file,
                request.labelFileCreationRequest,
                project,
            )
            request.labelFile = mvlabelfile

        if request.method == "manual":
            assert request.manualFrameOptions is not None
            # Ensure non-negative, unique, frame indices sorted ascending
            request.manualFrameOptions.frame_index_list = list(
                sorted(
                    set(
                        idx
                        for idx in request.manualFrameOptions.frame_index_list
                        if idx >= 0
                    )
                )
            )
            if request.labelFile is not None:
                conflicts = conflicting_frame_paths(
                    project,
                    request.labelFile,
                    request.session,
                    request.manualFrameOptions.frame_index_list,
                    config,
                )
                if conflicts:
                    raise HTTPException(status_code=409, detail=conflict_detail(conflicts))

        job_id = jobs.register(
            jobs.new_id(jobs.JobKind.EXTRACT_FRAMES),
            jobs.JobKind.EXTRACT_FRAMES,
            project_key=request.projectKey,
            inputs=_extract_inputs(request, project),
        )
        try:
            await run_in_threadpool(
                extract_frames_task,
                config,
                request.session,
                project,
                request.labelFile,
                on_progress,
                request.method,
                request.options,
                request.manualFrameOptions,
            )
        except ExtractedFrameConflict as exc:
            jobs.finish(job_id, jobs.JobState.FAILED, "Some frames are already labeled or queued.")
            raise HTTPException(status_code=409, detail=conflict_detail(exc.paths)) from exc
        except BaseException as exc:
            jobs.finish(job_id, jobs.JobState.FAILED, str(exc) or type(exc).__name__)
            raise
        jobs.finish(job_id)

    return "ok"


def _extract_inputs(request: ExtractFramesRequest, project: Project) -> str:
    """What an extraction reads, for the Jobs screen: "session s1 · 20 frames"."""
    if request.method == "manual" and request.manualFrameOptions is not None:
        count = len(request.manualFrameOptions.frame_index_list)
    elif request.options is not None:
        count = request.options.nFrames
    else:
        count = None
    views = request.session.views
    name = (
        session_of(Path(views[0].videoPath).stem, list(project.config.view_names or []))
        if views
        else "?"
    )
    text = f"session {name}"
    if count is not None:
        text += f" · {count} frame{'s' if count != 1 else ''}"
    return text


class ValidateExtractFramesResponse(BaseModel):
    """Paths already labeled or queued. Empty means the extract may proceed."""

    conflicts: list[str]


@router.post("/app/v0/rpc/validateExtractFrames")
def validate_extract_frames(
    request: ExtractFramesRequest,
    config: Config = Depends(deps.config),
    project_info_getter: ProjectInfoGetter = Depends(deps.project_info_getter),
) -> ValidateExtractFramesResponse:
    """Report manual-extract conflicts. Does not write frames."""
    if request.method != "manual":
        raise HTTPException(
            status_code=400,
            detail="Only manual extraction can be checked before it runs.",
        )
    project: Project = project_info_getter(request.projectKey)
    view_problem = session_view_message(request.session, project)
    if view_problem:
        raise HTTPException(status_code=422, detail=view_problem)
    if request.labelFile is None or request.manualFrameOptions is None:
        return ValidateExtractFramesResponse(conflicts=[])
    conflicts = conflicting_frame_paths(
        project,
        request.labelFile,
        request.session,
        request.manualFrameOptions.frame_index_list,
        config,
    )
    return ValidateExtractFramesResponse(conflicts=conflicts)


def init_label_file(
    labelFileCreationRequest: LabelFileCreationRequest,
    project: Project,
) -> MVLabelFile:
    """Create empty label CSV files for each view according to the template, returning an MVLabelFile."""
    # Map of view to label file path
    files_to_create = []
    if "*" in labelFileCreationRequest.labelFileTemplate:
        views = project.config.view_names or []
        assert views and len(views) > 0
        lfviews = []
        for view in views:
            files_to_create.append(
                project.paths.data_dir
                / (
                    labelFileCreationRequest.labelFileTemplate.replace("*", view)
                    + ".csv"
                )
            )
            lfviews.append(LabelFileView(csvPath=files_to_create[-1], viewName=view))
        mvlabelfile = MVLabelFile(views=lfviews)

    else:
        files_to_create.append(
            project.paths.data_dir
            / (labelFileCreationRequest.labelFileTemplate + ".csv")
        )
        mvlabelfile = MVLabelFile(
            views=[LabelFileView(csvPath=files_to_create[0], viewName="unknown")]
        )

    for p in files_to_create:
        if p.exists():
            with p.open("r") as file:
                line_count = 0
                for _ in file:
                    line_count += 1
                    if line_count >= 3:
                        raise ValueError(
                            f"Label file {p} already exists and is not empty. Stopping to prevent data loss."
                        )

    # Create the DataFrame (it's the same for all files)
    keypoint_names = project.config.keypoint_names or []
    assert len(keypoint_names) > 0
    column_levels = [["scorer"], keypoint_names, ["x", "y"]]
    column_names = ["scorer", "bodyparts", "coords"]
    column_index = pd.MultiIndex.from_product(column_levels, names=column_names)
    df = pd.DataFrame([], index=[], columns=column_index)

    # Create the label files
    for p in files_to_create:
        assert p.suffix == ".csv"
        df.to_csv(p)

    return mvlabelfile
