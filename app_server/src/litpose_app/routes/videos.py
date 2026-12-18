"""RPC endpoints for video upload, transcoding, and status streaming."""

from __future__ import annotations

import copy
import json
import logging
import math
import os
import re
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from litpose_app.rootconfig import RootConfig

from .. import deps, jobs
from ..datatypes import Project
from ..deps import ProjectInfoGetter
from ..ignored_video_dirs import ignored_video_dirs
from ..paths.project_videos import project_video_root
from ..project_cache import drop_video_probe
from ..session_view import rsplit_session_view
from ..tasks import transcode_fine

logger = logging.getLogger(__name__)
router = APIRouter()


# -----------------------------
# Filename parsing/validation
# -----------------------------
ALLOWED_FILENAME_RE = re.compile(r"^[A-Za-z0-9_.\-]+$")


def parse_session_view(
    filename: str, is_multiview: bool = True
) -> tuple[str, str | None, str]:
    """Parse filename and validate rules.

    Returns (session, view, ext)
    """
    if not ALLOWED_FILENAME_RE.match(filename):
        raise HTTPException(status_code=400, detail="Invalid filename characters.")
    if "/" in filename or ".." in filename:
        raise HTTPException(
            status_code=400, detail="Invalid filename path components."
        )
    stem, dot, ext = filename.rpartition(".")
    if dot == "":
        raise HTTPException(
            status_code=400, detail="Filename must include an extension."
        )

    if not is_multiview:
        # singleview: session.ext
        return stem, None, ext

    if "_" not in stem:
        raise HTTPException(
            status_code=400,
            detail="Filename must be of the form session_view.ext",
        )
    parts = rsplit_session_view(stem)
    if parts is None:
        raise HTTPException(
            status_code=400, detail="Invalid session/view in filename."
        )
    session, view = parts
    return session, view, ext


# -----------------------------
# Paths and singletons
# -----------------------------
def uploads_dir(root_config: RootConfig) -> Path:
    """Return (creating if needed) the system-level uploads directory."""
    d = root_config.LP_SYSTEM_DIR / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d


def videos_dir_for_project(project: Project) -> Path:
    """Return (creating if needed) the videos directory within the project's data dir."""
    d = project.paths.data_dir / "videos"
    d.mkdir(parents=True, exist_ok=True)
    return d


_executor: ThreadPoolExecutor | None = None
_status_lock = threading.RLock()
_futures_by_file: dict[str, Future] = {}


def get_executor() -> ThreadPoolExecutor:
    """Return (creating if needed) the module-level thread pool for transcoding tasks."""
    global _executor
    if _executor is None:
        # Modest default; ffmpeg itself is multi-core. Keep pool small.
        cpu = os.cpu_count() or 2
        transcode_workers = max(1, math.ceil(cpu / 10))
        _executor = ThreadPoolExecutor(
            max_workers=transcode_workers, thread_name_prefix="video-transcode"
        )
    return _executor


# -----------------------------
# Status tracking
# -----------------------------


class TranscodeStatus(str):
    """String constants for transcode task lifecycle states."""

    PENDING = "PENDING"
    ACTIVE = "ACTIVE"
    DONE = "DONE"
    ERROR = "ERROR"


@dataclass
class VideoTaskStatus:
    """Mutable in-memory state for one video transcode task."""

    filename: str
    transcodeStatus: str = TranscodeStatus.PENDING
    framesDone: int | None = None
    totalFrames: int | None = None
    error: str | None = None


_status_by_file: dict[str, VideoTaskStatus] = {}


def _get_or_create_status_nolock(filename: str) -> VideoTaskStatus:
    """Internal helper. Caller must hold _status_lock."""
    s = _status_by_file.get(filename)
    if s is None:
        s = VideoTaskStatus(filename=filename)
        _status_by_file[filename] = s
    return s


def get_or_create_status(filename: str) -> VideoTaskStatus:
    """Return a snapshot copy of the current status (thread‑safe).

    The returned object is a deep copy, so callers must not mutate it expecting
    global state to change; use ``set_status`` for updates.
    """
    with _status_lock:
        s = _get_or_create_status_nolock(filename)

    return copy.deepcopy(s)


def set_status(filename: str, **kwargs) -> None:
    """Update fields on the file's VideoTaskStatus in-place (thread-safe)."""
    with _status_lock:
        st = _get_or_create_status_nolock(filename)
        for k, v in kwargs.items():
            setattr(st, k, v)


def _status_snapshot_dict(filename: str) -> dict:
    """Return a thread-safe snapshot dict of the current status for filename."""
    # Use the deepcopying accessor and convert to dict for SSE/JSON responses.
    st = get_or_create_status(filename)
    return asdict(st)


# -----------------------------
# Models
# -----------------------------
class GetVideoStatusRequest(BaseModel):
    """Request to poll the transcode status for a specific filename."""

    filename: str


class GetVideoStatusResponse(BaseModel):
    """Current transcode progress for a single video file."""

    transcodeStatus: str
    framesDone: int | None = None
    totalFrames: int | None = None
    error: str | None = None


# -----------------------------
# Helpers
# -----------------------------
def _atomic_save(dst: Path, src_file: UploadFile) -> None:
    """Atomically save an uploaded file to destination path.

    Writes to a temporary file alongside the destination and then moves it into
    place to avoid partially written results on failure.
    """
    tmp = dst.with_suffix(dst.suffix + ".tmp")
    with tmp.open("xb") as out:
        # Copy in chunks to satisfy type checkers and keep memory usage modest
        while True:
            chunk = src_file.file.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)
    tmp.replace(dst)


def _ffprobe_total_frames(path: Path) -> int | None:
    """Return the total frame count of path via ffprobe, or None on any error."""
    try:
        import subprocess

        cmd = [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-count_frames",
            "-show_entries",
            "stream=nb_read_frames",
            "-of",
            "default=nokey=1:noprint_wrappers=1",
            str(path),
        ]
        res = subprocess.run(
            cmd, capture_output=True, text=True
        )
        if res.returncode != 0:
            return None
        value = res.stdout.strip()
        return int(value) if value.isdigit() else None
    except Exception:
        return None


def _stream_sse_sync(gen: Iterator[dict]) -> Iterator[str]:
    """Wrap a sync iterator of dict payloads into SSE text events.

    Yields lines formatted as Server-Sent Events where each payload is JSON
    serialized and emitted as a single `data: ...` event followed by a blank line.
    """
    for payload in gen:
        data = json.dumps(payload)
        yield f"data: {data}\n\n"


def _shown_path(path: Path, data_dir: Path) -> str:
    """``path`` relative to the data directory when it is inside it, else its name."""
    try:
        return path.resolve().relative_to(Path(data_dir).resolve()).as_posix()
    except ValueError:
        return path.name


def _start_transcode_background(
    filename: str,
    input_path: Path,
    output_path: Path,
    delete_on_success: bool = False,
    status_key: str | None = None,
    finalize: Callable[[], None] | None = None,
    project_key: str | None = None,
    item: str | None = None,
) -> Future:
    """Start an ffmpeg transcode of input_path → output_path in the background, returning the Future.

    ``status_key`` defaults to ``filename``. In-place jobs pass the absolute path so
    ``videos/foo.mp4`` and ``videos_test/foo.mp4`` do not share one status entry.
    ``finalize`` runs after ffmpeg succeeds and before DONE (used to replace the
    original with the temp output). ``project_key`` and ``item`` (the video, as the
    user knows it) label the job on the Jobs screen, whose Stop ends ffmpeg: the output
    written so far is removed and the source is kept.
    """
    key = status_key or filename
    # If already running, return existing future
    with _status_lock:
        fut = _futures_by_file.get(key)
        if fut is not None and not fut.done():
            return fut

    # Compute total frames once
    total = _ffprobe_total_frames(input_path)
    set_status(
        key, totalFrames=total, transcodeStatus=TranscodeStatus.ACTIVE, error=None
    )

    stop_requested = threading.Event()
    proc_holder: list = []

    def _stop() -> None:
        stop_requested.set()
        if proc_holder:
            try:
                proc_holder[0].terminate()
            except Exception:
                pass

    job_id = jobs.register(
        jobs.new_id(jobs.JobKind.TRANSCODE),
        jobs.JobKind.TRANSCODE,
        project_key=project_key,
        inputs=item or filename,
        unit="frames",
        stop=_stop,
    )
    jobs.update(job_id, completed=0, total=total)

    def _run() -> None:
        """Run ffmpeg in a subprocess, streaming frame progress into the status store."""
        try:
            import subprocess

            cmd = [
                "ffmpeg",
                "-i",
                str(input_path),
                *transcode_fine.FFMPEG_OPTIONS,
                "-y",
                str(output_path),
            ]
            process = subprocess.Popen(
                cmd,
                # FFmpeg logs progress info and errors to stderr, stdout is not needed
                stderr=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                text=True,
            )
            proc_holder.append(process)
            if stop_requested.is_set():
                process.terminate()
            frames_done_local = 0
            assert process.stderr is not None
            for line in process.stderr:
                print(f"ffmpeg[{threading.get_ident()}]: {line}", end="")
                if "frame=" in line:
                    m = re.search(r"frame=\s*(\d+)", line)
                    if m:
                        frames_done_local = int(m.group(1))
                        set_status(key, framesDone=frames_done_local)
                        jobs.update(job_id, completed=frames_done_local)

            # Ensure process has finished if wait() is available (mock Popen may not implement it)
            try:
                process.wait()
            except AttributeError:
                pass
            # A Stop that lands after ffmpeg finished well keeps the finished output.
            if stop_requested.is_set() and not (process.returncode == 0 and output_path.exists()):
                output_path.unlink(missing_ok=True)
                set_status(key, transcodeStatus=TranscodeStatus.ERROR, error="Stopped from the Jobs screen.")
                jobs.finish(job_id, jobs.JobState.STOPPED)
                return
            if process.returncode == 0 and output_path.exists():
                try:
                    if finalize is not None:
                        finalize()
                except Exception as e:
                    set_status(
                        key,
                        transcodeStatus=TranscodeStatus.ERROR,
                        error=f"Failed to replace video: {e}",
                    )
                    jobs.finish(job_id, jobs.JobState.FAILED, f"Failed to replace video: {e}")
                    return
                set_status(
                    key,
                    transcodeStatus=TranscodeStatus.DONE,
                    framesDone=frames_done_local,
                )
                jobs.finish(job_id)
                if delete_on_success:
                    try:
                        input_path.unlink()
                    except FileNotFoundError:
                        pass
            else:
                set_status(
                    key,
                    transcodeStatus=TranscodeStatus.ERROR,
                    error=f"FFmpeg failed with code {process.returncode}",
                )
                jobs.finish(job_id, jobs.JobState.FAILED, f"FFmpeg failed with code {process.returncode}")
                if finalize is not None:
                    output_path.unlink(missing_ok=True)
        except Exception as e:
            # Ensure terminal state on unexpected errors (e.g., ffmpeg missing)
            set_status(
                key,
                transcodeStatus=TranscodeStatus.ERROR,
                error=f"Exception during transcode: {e}",
            )
            jobs.finish(job_id, jobs.JobState.FAILED, f"Exception during transcode: {e}")
            if finalize is not None:
                output_path.unlink(missing_ok=True)

    executor = get_executor()
    future = executor.submit(_run)
    with _status_lock:
        _futures_by_file[key] = future
    return future


def resolve_project_video(path: Path, project: Project) -> Path:
    """Resolve ``path`` and require a file under a data-dir folder named ``videos*``."""
    if not path.is_absolute():
        raise HTTPException(status_code=400, detail="path must be absolute.")
    resolved = path.resolve()
    if not resolved.is_file():
        raise HTTPException(status_code=404, detail="Input file not found.")
    if project_video_root(
        resolved, project.paths.data_dir, ignored_video_dirs(project.project_key)
    ) is None:
        raise HTTPException(
            status_code=400,
            detail=(
                "File must be inside a data-directory folder whose name starts with videos."
            ),
        )
    return resolved


def _in_place_temp_path(src: Path) -> Path:
    """Sibling temp file ffmpeg can write without clobbering ``src``."""
    return src.with_name(f".{src.stem}.allintra.tmp.mp4")


def _replace_with_transcode(src: Path, tmp: Path) -> None:
    """Move the temp all-intra file onto ``src``, keeping the result as .mp4 in the same folder."""
    final = src.with_suffix(".mp4")
    os.replace(tmp, final)
    if final.resolve() != src.resolve() and src.exists():
        src.unlink()


# -----------------------------
# Routes
# -----------------------------
@router.post("/app/v0/rpc/UploadVideo")
def upload_video(
    projectKey: str = Form(...),
    filename: str = Form(...),
    should_overwrite: bool = Form(False),
    file: UploadFile = File(...),
    root_config: RootConfig = Depends(deps.root_config),
    project_info_getter: ProjectInfoGetter = Depends(deps.project_info_getter),
) -> dict:
    """Upload a single video file to the server's uploads directory.

    This endpoint accepts a browser-style multipart/form-data upload. The file
    is written atomically to `~/.lightning-pose/uploads/<filename>` and the
    in-memory task status is updated to mark the upload as DONE.

    Parameters
    - projectKey: Project identifier used to validate the project exists.
    - filename: Must be of the form `session_view.ext` with allowed characters.
    - should_overwrite: If false and a file already exists at the destination,
      the request fails with 409. If true, it will overwrite.
    - file: The uploaded file.

    Returns
    - JSON object `{ "ok": true }` on success.

    Errors
    - 400: Invalid filename format or characters.
    - 409: File exists and `should_overwrite` is false.
    """
    # Validate project exists (also used to set videos dir later)
    project = project_info_getter(projectKey)
    # Validate filename
    parse_session_view(filename, is_multiview=len(project.config.view_names) > 0)

    # Determine upload path
    dst = root_config.UPLOADS_DIR / filename
    if dst.exists() and not should_overwrite:
        raise HTTPException(
            status_code=409,
            detail="File already exists. Set should_overwrite to replace.",
        )
    try:
        _atomic_save(dst, file)
    finally:
        file.file.close()

    return {"ok": True}


@router.post("/app/v0/rpc/GetVideoStatus")
def get_video_status(
    request: GetVideoStatusRequest,
    root_config: RootConfig = Depends(deps.root_config),
) -> GetVideoStatusResponse:
    """Get the current upload/transcode status for a given filename.

    Parameters
    - request: JSON body `{ "filename": "session_view.ext" }`.

    Returns
    - `GetVideoStatusResponse` including `transcodeStatus`,
      `framesDone`, `totalFrames`, and optional `error` string.
    """
    st = get_or_create_status(request.filename)
    return GetVideoStatusResponse(
        transcodeStatus=st.transcodeStatus,
        framesDone=st.framesDone,
        totalFrames=st.totalFrames,
        error=st.error,
    )


UPLOADS_SCHEME = "uploads://"


def _resolve_input_path(inputPath: str, uploads_dir: Path) -> tuple[Path, bool]:
    """Resolve inputPath to an absolute Path and whether it lives in the uploads dir.

    Accepts either ``uploads://<filename>`` (a sentinel for the uploads directory)
    or a plain absolute path.  Returns ``(resolved_path, is_upload)``.
    """
    if inputPath.startswith(UPLOADS_SCHEME):
        name = inputPath[len(UPLOADS_SCHEME):]
        if not name or "/" in name or ".." in name:
            raise HTTPException(status_code=400, detail="Invalid uploads:// path.")
        return uploads_dir / name, True
    p = Path(inputPath)
    if not p.is_absolute():
        raise HTTPException(status_code=400, detail="inputPath must be absolute or use uploads:// scheme.")
    try:
        p.resolve().relative_to(p.resolve())  # normalise; raises nothing
    except Exception:
        pass
    return p, False


@router.get("/app/v0/sse/TranscodeVideo")
def transcode_video(
    projectKey: str,
    inputPath: str,
    should_overwrite: bool = False,
    root_config: RootConfig = Depends(deps.root_config),
    project_info_getter: ProjectInfoGetter = Depends(deps.project_info_getter),
) -> StreamingResponse:
    """Start or attach to a background transcode and stream progress via SSE.

    This endpoint starts a background ffmpeg transcode of an input file into
    the project videos directory ``<project.data_dir>/videos/<basename>``.
    Progress events are streamed as Server-Sent Events (SSE), each event being
    a JSON serialization of the current ``VideoTaskStatus`` for the file.

    Query Parameters
    - projectKey: Project identifier used to resolve the output videos folder.
    - inputPath: Either ``uploads://<filename>`` (file in the system uploads
      directory) or an absolute filesystem path to the source video.
    - should_overwrite: If false and output exists, a single DONE event is
      emitted immediately without starting a new transcode.

    Event payload shape
    - ``{ "transcodeStatus": "PENDING|ACTIVE|DONE|ERROR", "framesDone": int|null, "totalFrames": int|null, "error": str|null }``

    Behavior
    - If the output already exists and overwrite is false, emits one DONE event.
    - Otherwise, launches a single background task per filename and polls
      status periodically until reaching DONE or ERROR.
    - The source file is deleted after a successful transcode only when it
      originated from the uploads directory (``uploads://`` scheme).
    """
    project: Project = project_info_getter(projectKey)

    in_path, is_upload = _resolve_input_path(inputPath, root_config.UPLOADS_DIR)
    filename = in_path.name
    # Validate filename (prevents path traversal in output dir)
    parse_session_view(filename, is_multiview=len(project.config.view_names) > 0)

    if not in_path.exists():
        raise HTTPException(
            status_code=404,
            detail="Input file not found.",
        )

    out_dir = videos_dir_for_project(project)
    out_path = out_dir / Path(filename).with_suffix(".mp4")
    if out_path.exists() and not should_overwrite:
        # Already done – mark and return a single DONE event
        set_status(
            filename,
            transcodeStatus=TranscodeStatus.DONE,
        )

        def _single_sync() -> Iterator[dict]:
            """Yield one DONE status event for an output file that already exists."""
            # Ensure upload status reflects disk state, then return a snapshot
            yield _status_snapshot_dict(filename)

        return StreamingResponse(
            _stream_sse_sync(_single_sync()), media_type="text/event-stream"
        )

    # Ensure parent exists
    out_dir.mkdir(parents=True, exist_ok=True)

    # Start background transcode if needed
    _start_transcode_background(
        filename,
        in_path,
        out_path,
        delete_on_success=is_upload,
        project_key=projectKey,
        item=_shown_path(out_path, project.paths.data_dir),
    )

    def poller_sync() -> Iterator[dict]:
        """Poll transcode status every 250 ms and yield events until DONE or ERROR."""
        import time

        while True:
            payload = _status_snapshot_dict(filename)
            yield payload
            if payload["transcodeStatus"] in (
                TranscodeStatus.DONE,
                TranscodeStatus.ERROR,
            ):
                break
            time.sleep(0.25)

    return StreamingResponse(
        _stream_sse_sync(poller_sync()), media_type="text/event-stream"
    )


class RenameVideoRequest(BaseModel):
    """Rename a video that already lives under a ``videos*`` data-directory folder."""

    projectKey: str
    path: str
    newFilename: str


class RenameVideoResponse(BaseModel):
    """Absolute path of the video after a successful rename."""

    ok: bool
    path: str


@router.get("/app/v0/sse/TranscodeVideoInPlace")
def transcode_video_in_place(
    projectKey: str,
    inputPath: str,
    project_info_getter: ProjectInfoGetter = Depends(deps.project_info_getter),
) -> StreamingResponse:
    """Transcode a project video to all-intra and replace it in the same folder.

    ``inputPath`` must be an absolute path under a direct child of the data
    directory whose name starts with ``videos`` (including nested files).
    ffmpeg writes a temp sibling, then that file replaces the original (non-mp4
    sources become ``.mp4`` and the old file is removed). Progress uses the
    same ``VideoTaskStatus`` SSE payload as ``TranscodeVideo``, keyed by the
    absolute path.
    """
    project: Project = project_info_getter(projectKey)
    src = resolve_project_video(Path(inputPath), project)
    parse_session_view(src.name, is_multiview=len(project.config.view_names) > 0)

    tmp = _in_place_temp_path(src)
    key = str(src)

    def _finalize() -> None:
        final = src.with_suffix(".mp4")
        _replace_with_transcode(src, tmp)
        drop_video_probe(project.paths.data_dir, final)
        if final.resolve() != src.resolve():
            drop_video_probe(project.paths.data_dir, src)

    _start_transcode_background(
        src.name,
        src,
        tmp,
        delete_on_success=False,
        status_key=key,
        finalize=_finalize,
        project_key=projectKey,
        item=_shown_path(src, project.paths.data_dir),
    )

    def poller_sync() -> Iterator[dict]:
        """Poll transcode status every 250 ms and yield events until DONE or ERROR."""
        import time

        while True:
            payload = _status_snapshot_dict(key)
            yield payload
            if payload["transcodeStatus"] in (
                TranscodeStatus.DONE,
                TranscodeStatus.ERROR,
            ):
                break
            time.sleep(0.25)

    return StreamingResponse(
        _stream_sse_sync(poller_sync()), media_type="text/event-stream"
    )


@router.post("/app/v0/rpc/RenameVideo")
def rename_video(
    request: RenameVideoRequest,
    project_info_getter: ProjectInfoGetter = Depends(deps.project_info_getter),
) -> RenameVideoResponse:
    """Rename a video inside its current ``videos*`` folder.

    The new filename must pass ``parse_session_view``. The file is not moved
    between folders. Returns 409 when the destination already exists.
    """
    project = project_info_getter(request.projectKey)
    src = resolve_project_video(Path(request.path), project)
    parse_session_view(
        request.newFilename, is_multiview=len(project.config.view_names) > 0
    )
    dest = src.parent / request.newFilename
    if dest.resolve() == src.resolve():
        return RenameVideoResponse(ok=True, path=str(src))
    if dest.exists():
        raise HTTPException(
            status_code=409,
            detail="A file with that name already exists.",
        )
    src.rename(dest)
    return RenameVideoResponse(ok=True, path=str(dest))


# -----------------------------
# Startup cleanup
# -----------------------------
def cleanup_old_uploads(rc: RootConfig) -> None:
    """Delete uploads older than 24 hours in the system uploads directory.

    Runs at application startup as a best-effort maintenance task. Any
    exceptions during individual file deletions are ignored to avoid blocking
    app startup.
    """
    cutoff = datetime.now() - timedelta(hours=24)
    try:
        for p in rc.UPLOADS_DIR.glob("*"):
            try:
                mtime = datetime.fromtimestamp(p.stat().st_mtime)
                if mtime < cutoff:
                    p.unlink(missing_ok=True)
            except Exception:
                # best-effort cleanup
                continue
    except Exception:
        logger.exception("Failed to cleanup old uploads directory")
