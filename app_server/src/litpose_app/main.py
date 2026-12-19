"""
All our methods are RPC style (http url corresponds to method name).
They should be POST requests, /rpc/<method_name>.
Request body is some object (pydantic model).
Response body is some object pydantic model.

The client expects all RPC methods to succeed. If any RPC doesn't
return the expected response object, it will be shown as an
error in a dialog to the user. So if the client is supposed to
handle the error in any way, for example, special form validation UX
like underlining the invalid field,
then the information about the error should be included in a valid
response object rather than raised as a python error.

File server to serve csv and video files.
FileResponse supports range requests for video buffering.
For security - only supports reading out of data_dir and model_dir
If we need to read out of other directories, they should be added to Project Info.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import multiprocessing
import sys
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from textwrap import dedent

import anyio
import uvicorn
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from starlette import status
from starlette.responses import Response
from starlette.staticfiles import StaticFiles

from . import deps
from .image_formats import browser_image_type, lp_only_format, lp_only_message
from .migrations import run_migrations_for_all_projects
from .rootconfig import RootConfig
from .routes.labeler.multiview_autolabel import warm_up_anipose
from .routes.videos import cleanup_old_uploads
from .train_scheduler import _train_scheduler_process_target
from .utils.check_for_upgrade import check_for_upgrade
from .utils.file_response import file_response
from .utils.gpu_lock import clear_stale_gpu_task
from .utils.process_tree import stop_process_tree

## Setup logging
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)


class NoisyEndpointFilter(logging.Filter):
    """Filter out 200 OK logs for noisy polling endpoints."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Return False to suppress 200 OK logs for high-frequency polling paths."""
        # uvicorn access logs have the following format for record.args:
        # (client_addr, method, path, http_version, status_code)
        if record.args and len(record.args) >= 5:
            path = record.args[2]
            status_code = record.args[4]
            if status_code == 200:
                if path in [
                    "/app/v0/rpc/listModels",
                    "/app/v0/task/active",
                    "/app/v0/rpc/listJobs",
                ]:
                    return False
            if str(path).startswith("/app/v0/files/"):
                return False
        return True


# Add filter to uvicorn.access logger to silence noisy polling requests
logging.getLogger("uvicorn.access").addFilter(NoisyEndpointFilter())


## Configure additional things to happen on server startup and shutdown.
@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Run startup tasks (migrations, scheduler, GPU cleanup) and yield for request serving."""
    # Start apscheduler, which is responsible for executing background tasks
    cleanup_old_uploads(deps.root_config())

    await anyio.to_thread.run_sync(run_migrations_for_all_projects, deps.root_config())

    # Warm up anipose in the background (first run is ~1-2s slow).
    asyncio.create_task(anyio.to_thread.run_sync(warm_up_anipose))
    # Ask LP once whether there is CUDA, for Run inference's "Frames at a time" (~3 s).
    asyncio.create_task(anyio.to_thread.run_sync(inference.server_accelerator))

    # Ask LP about its pre-trained models now (a separate process that loads torch),
    # so the Models page doesn't wait for it.
    pretrained.warm_up()

    # Clear stale GPU lock info on startup if the OS lock is free.
    # This covers any task type (inference, training) that might have survived
    # a crash but is no longer actually running.
    clear_stale_gpu_task()

    # Start model train scheduler loop in a separate process
    try:
        logger.info("Starting train scheduler in a separate process...")
        # Use 'spawn' start method.
        # This ensures a fresh process that doesn't inherit uvicorn's signal handlers,
        # allowing KeyboardInterrupt to work correctly without manual resets.
        ctx = multiprocessing.get_context("spawn")
        _train_scheduler_process = ctx.Process(
            target=_train_scheduler_process_target, daemon=True
        )
        _train_scheduler_process.start()
        app.state.train_scheduler_process = _train_scheduler_process
        logger.info(f"Started train scheduler process [{_train_scheduler_process.pid}]")
    except Exception:
        logger.exception("Failed to start train scheduler process")

    yield  # Application is now ready to receive requests

    # Stop what the server started (#217): running inference, then the scheduler,
    # which stops its training and marks the run FAILED with a reason.
    await anyio.to_thread.run_sync(_stop_background_processes, app)


def _stop_background_processes(app: FastAPI) -> None:
    """Stop inference subprocesses, LP helpers (a pre-trained model's download) and the
    train scheduler, with all their children."""
    inference.cancel_all_inference_tasks()
    pretrained.stop_helpers()
    proc = getattr(app.state, "train_scheduler_process", None)
    if proc is not None and proc.is_alive():
        logger.info(f"Stopping train scheduler process [{proc.pid}]")
        # Long enough for the scheduler to stop its own training (up to ~20 s).
        stop_process_tree(proc.pid, timeout=30)
        proc.join(timeout=5)


app = FastAPI(lifespan=lifespan)

router = APIRouter()
from .routes import (
    config_root,
    configs,
    extract_frames,
    ffprobe,
    inference,
    jobs,
    labeler,
    models,
    pretrained,
    project,
    rename_project_files,
    rglob,
    validate_files,
    videos,
)

router.include_router(ffprobe.router)
router.include_router(rglob.router)
router.include_router(labeler.router)
router.include_router(project.router)
router.include_router(extract_frames.router)
router.include_router(configs.router)
router.include_router(config_root.router)
router.include_router(models.router)
router.include_router(pretrained.router)
router.include_router(videos.router)
router.include_router(inference.router)
router.include_router(jobs.router)
router.include_router(validate_files.router)
router.include_router(rename_project_files.router)
app.include_router(router)


@app.exception_handler(Exception)
async def debug_exception_handler(request: Request, exc: Exception) -> Response:
    """Puts error stack trace in response when any server exception occurs.

    By default, FastAPI returns 500 "internal server error" on any Exception
    that is not a subclass of HttpException. This is usually recommended in production apps.

    In our app, it's more convenient to expose exception details to the user. The
    security risk is minimal."""
    import traceback

    return Response(
        status_code=500,
        content="".join(
            traceback.format_exception(type(exc), value=exc, tb=exc.__traceback__)
        ),
        headers={"Content-Type": "text/plain"},
    )


# Non-image files the files route serves. Images: see image_formats.
_DATA_FILE_SUFFIXES = (".csv", ".mp4", ".unlabeled", ".jsonl", ".log")


@app.get("/app/v0/files/{file_path:path}")
async def read_file(request: Request, file_path: Path) -> Response:
    """Serve project data files (CSV, video, images) with allowlist extension enforcement."""
    suffix = file_path.suffix.lower()
    image_type = browser_image_type(file_path)
    # Prevent secrets like /etc/passwd and ~/.ssh/ from being leaked.
    if image_type is None and suffix not in _DATA_FILE_SUFFIXES:
        lp_only = lp_only_format(file_path)
        detail = (
            lp_only_message(lp_only)
            if lp_only
            else "File type not supported: " + file_path.suffix
        )
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)
    file_path = Path("/") / file_path

    # Prevent browser caching of data files (video and image caching are fine, (for now)).
    # no-cache: browser must check if its cached value is still valid (but can still use its cached value if so).
    headers = None if image_type or suffix == ".mp4" else {"Cache-Control": "no-cache"}
    # Set image types ourselves: mimetypes can be missing newer formats (AVIF)
    # or be wrong on some systems. None lets FileResponse guess as before.
    partial = functools.partial(
        file_response, request, file_path, headers=headers, media_type=image_type
    )
    response = await anyio.to_thread.run_sync(partial)
    return response


###########################################################################
# Serving angular
#
# In dev mode, `ng serve` serves ng, and proxies to us for backend requests.
# In production mode, we will serve ng.
# This is necessary to use HTTP2 for faster concurrent request performance (ng serve doesn't support it).
###########################################################################


# Serve ng assets (js, css)
STATIC_DIR = Path(__file__).parent / "ngdist" / "ng_app" / "browser"
if not STATIC_DIR.is_dir():
    message = dedent("""
        ⚠️  Warning: We couldn't find the necessary static assets (like HTML, CSS, JavaScript files).
        As a result, only the HTTP API is currently running.

        This usually happens if you've cloned the source code directly.
        To fix this and get the full application working, you'll need to either:

        - Build the application: see CONTRIBUTING.md (dev servers) or DEV.md (`scripts/build/build_ui.sh`).
        - Copy static files: Obtain these files from a PyPI source distribution of a released
        version and place them in:

            {STATIC_DIR}
        """)
    # print(f'{Fore.white}{Back.yellow}{message}{Style.reset}', file=sys.stderr)
    print(f"{message}", file=sys.stderr)

app.mount("/static", StaticFiles(directory=STATIC_DIR, check_dir=False), name="static")


@app.get("/favicon.ico")
async def favicon() -> FileResponse:
    """Serve the app favicon."""
    return FileResponse(
        Path(__file__).parent / "ngdist" / "ng_app" / "browser" / "favicon.ico"
    )


# Catch-all route. serve index.html.
@app.get("/{full_path:path}")
def index(rc: RootConfig = Depends(deps.root_config)) -> HTMLResponse:
    """Serve the Angular SPA index.html for all non-API routes."""
    index_path = Path(__file__).parent / "ngdist" / "ng_app" / "browser" / "index.html"
    content = index_path.read_text(encoding="utf-8")
    analytics_tag_placeholder = "<!-- ANALYTICS_TAG_PLACEHOLDER -->"
    assert analytics_tag_placeholder in content

    # Skip analytics tag insertion if DO_NOT_TRACK is set
    import os

    if os.environ.get("DO_NOT_TRACK") != "1":
        content = content.replace(analytics_tag_placeholder, rc.UMAMI_ANALYTICS_TAG)

    return HTMLResponse(content=content)


def run_app(host: str, port: int) -> None:
    """Start the uvicorn server after printing usage-tracking notice and checking for upgrades."""
    import os

    if os.environ.get("DO_NOT_TRACK") != "1":
        usage_message = dedent("""
            ================================================================================
            📊  Lightning Pose App Usage Tracking

            To help us improve this tool and secure future grant funding, launching the app
            in your browser will initiate web event tracking via analytics provider Umami.

            To opt out, please restart the app with the environment variable DO_NOT_TRACK=1
            For example: DO_NOT_TRACK=1 litpose run_app
            ================================================================================
            """)
        print(usage_message, file=sys.stderr)
    else:
        logger.info("App tracking is opted out, skipping analytics tag insertion")

    check_for_upgrade()
    uvicorn.run(app, host=host, port=port, timeout_graceful_shutdown=1)
