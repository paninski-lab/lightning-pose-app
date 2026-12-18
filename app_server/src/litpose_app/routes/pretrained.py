"""Ready-made models published by LP (Mighty Mouse): list, licence, download, add to a project.

LP does the work: ``hub.known_names`` / ``hub.download`` (through ``utils/lp_hub.py``, in a
process of its own because importing LP loads torch) and ``litpose predict <name>
--output-dir`` (``routes/inference.py``). The app adds what LP doesn't say yet (draft LP issue
LP-4): a title, the download size and the licence, in ``CATALOG``.

The licence is confirmed once per computer, before the first download or add, and recorded
in ``~/.lightning-pose/accepted_licenses.json``.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from litpose_app import deps
from litpose_app.datatypes import Project
from litpose_app.deps import ProjectInfoGetter
from litpose_app.pretrained_model import read_pretrained, write_pretrained
from litpose_app.rootconfig import RootConfig
from litpose_app.utils.predict_batch import LP_HF_ORG
from litpose_app.utils.process_tree import stop_process_tree

logger = logging.getLogger(__name__)

router = APIRouter()

LICENSE_ID = "cc-by-nc-4.0"
LICENSE_NAME = "CC BY-NC 4.0"
LICENSE_URL = "https://creativecommons.org/licenses/by-nc/4.0/"
ACCEPTED_LICENSES_FILE = "accepted_licenses.json"

MIGHTY_MOUSE_SUMMARY = (
    "Finds 42 points on a mouse's face, ears and front paws, with no labeling or training. "
    "Works best on head-fixed mice filmed from the side or the front of the face."
)

# The published models the app offers, by fixed name, in the order shown; the first is the
# default. A model LP publishes that isn't here is not offered until the app knows its size
# and licence. ``vit``: its backbone is a ViT, for "Frames at a time" before LP's config.yaml
# is in the download cache (a copied project); once it is, LP's config decides.
CATALOG: dict[str, dict] = {
    "mightymouse-v14-base": {
        "title": "Mighty Mouse v14 (base)",
        "summary": MIGHTY_MOUSE_SUMMARY,
        "size_mb": 345,
        "vit": True,
        "note": "The most accurate. Best with an NVIDIA graphics card.",
    },
    "mightymouse-v14-small": {
        "title": "Mighty Mouse v14 (small)",
        "summary": MIGHTY_MOUSE_SUMMARY,
        "size_mb": 87,
        "vit": True,
        "note": "About a quarter of the size and faster. For laptops and computers "
        "without an NVIDIA graphics card.",
    },
}
DEFAULT_MODEL = next(iter(CATALOG))

_LP_HUB = Path(__file__).resolve().parent.parent / "utils" / "lp_hub.py"


# LP helper processes running now, so server shutdown can stop them (#217).
_helpers_lock = threading.Lock()
_helpers: list[subprocess.Popen] = []


def running_helpers() -> list[subprocess.Popen]:
    with _helpers_lock:
        return list(_helpers)


def stop_helpers() -> None:
    """Stop every LP helper (an ask or a download) and what it started (server shutdown)."""
    for proc in running_helpers():
        stop_process_tree(proc.pid, timeout=5)


def run_lp_helper(*args: str, timeout: float | None = None) -> dict:
    """Run ``utils/lp_hub.py`` with ``args`` and return the JSON it prints. Tests replace this.

    With ``timeout`` (seconds), a helper still running then is stopped, with what it
    started, and this raises."""
    popen = subprocess.Popen(
        [sys.executable, str(_LP_HUB), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    with _helpers_lock:
        _helpers.append(popen)
    try:
        try:
            stdout, stderr = popen.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            stop_process_tree(popen.pid, timeout=5)
            popen.communicate()
            raise RuntimeError(
                f"Lightning Pose did not answer within {timeout:.0f} s (lp_hub.py {args[0]})"
            ) from None
    finally:
        with _helpers_lock:
            _helpers.remove(popen)
    proc = subprocess.CompletedProcess(popen.args, popen.returncode, stdout, stderr)
    # No answer at all: stopped (server shutdown reaps it first, so its code reads 0).
    if proc.returncode != 0 or not (stdout or "").strip():
        raise RuntimeError(_helper_error(proc) or f"lp_hub.py {args[0]} stopped before answering")
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _helper_error(proc: subprocess.CompletedProcess) -> str:
    """The helper's own one-line error, or else the last line of what it wrote."""
    out = (proc.stdout or "").strip().splitlines()
    if out:
        try:
            return json.loads(out[-1])["error"]
        except (ValueError, KeyError, TypeError):
            pass
    return _last_line(proc.stderr or "")


def _last_line(text: str) -> str:
    """The last non-empty line: for a Python traceback, the exception type and message."""
    return next((line.strip() for line in reversed(text.splitlines()) if line.strip()), "")


# What LP said (asked once per server start), downloads in progress, and the last
# download error per model.
_lock = threading.Lock()
_info: dict | None = None
# The ask in progress: callers meanwhile wait for its answer rather than ask again.
_info_pending: Future | None = None
# The last failed ask and when it ended (time.monotonic()): kept for FAILED_ASK_KEPT_S.
_info_failed: tuple[dict, float] | None = None
_downloading: set[str] = set()
_errors: dict[str, str] = {}

# Asking LP imports torch: several seconds, more on a cold disk. A helper still running
# after this long is stopped (a hung CUDA import, an HF_HOME that stopped answering).
INFO_TIMEOUT_S = 120.0
# How long a request waits for the ask before answering "still asking". The ask goes on
# in its own thread, so a slow LP never holds the server's request threads for long.
INFO_WAIT_S = 30.0
# A failed ask is the answer for this long, so page loads meanwhile don't each start a
# new torch import; after it, the next caller asks again.
FAILED_ASK_KEPT_S = 60.0
_now = time.monotonic


def reset_state() -> None:
    """Forget what LP said and any download state (tests)."""
    global _info, _info_pending, _info_failed
    with _lock:
        _info = None
        _info_pending = None
        _info_failed = None
        _downloading.clear()
        _errors.clear()


def _ask(pending: Future) -> None:
    """Ask LP (in its own thread) and give the answer to everyone waiting on ``pending``."""
    global _info, _info_pending, _info_failed
    try:
        info = run_lp_helper("info", timeout=INFO_TIMEOUT_S)
    except Exception as e:
        logger.warning("Could not ask LP about its published models: %s", e)
        info = None
        result = {"available": False, "error": str(e)}
    else:
        result = info
    with _lock:
        if info is not None:
            _info = info
        else:
            _info_failed = (result, _now())
        _info_pending = None
    pending.set_result(result)


def _lp_info(wait: float | None = INFO_WAIT_S) -> dict:
    """What LP said. Asking takes a process that imports torch (several seconds), so one
    ask runs at a time, in its own thread, and callers meanwhile wait for its answer, at
    most ``wait`` seconds. A failure is the answer for FAILED_ASK_KEPT_S, then the next
    caller asks again."""
    global _info_pending
    with _lock:
        if _info is not None:
            return _info
        if _info_failed is not None and _now() - _info_failed[1] < FAILED_ASK_KEPT_S:
            return _info_failed[0]
        pending = _info_pending
        if pending is None:
            pending = _info_pending = Future()
            threading.Thread(target=_ask, args=(pending,), name="lp-hub-info", daemon=True).start()
    if wait == 0:
        return {"available": False, "error": "Lightning Pose is still being asked."}
    try:
        return pending.result(timeout=wait)
    except FutureTimeout:
        return {
            "available": False,
            "error": "Lightning Pose has not answered yet (it is still starting). "
            "Try again in a minute.",
        }


def warm_up() -> None:
    """Ask LP in the background at server start, so the Models page doesn't wait for it."""
    _lp_info(wait=0)


def _offered(info: dict) -> list[str]:
    published = set(info.get("names", []))
    return [n for n in CATALOG if n in published]


def _check_name(name: str) -> None:
    info = _lp_info()
    if not info.get("available"):
        if info.get("error"):
            raise HTTPException(
                400, f"Could not ask Lightning Pose about its ready-made models: {info['error']}"
            )
        raise HTTPException(400, "The installed Lightning Pose has no ready-made models. "
                                 "Update Lightning Pose to 2.5.0 or later.")
    if name not in _offered(info):
        raise HTTPException(400, f"Unknown ready-made model: {name}")


# -----------------------------
# Licence
# -----------------------------

def _licenses_path(root_config: RootConfig) -> Path:
    return root_config.LP_SYSTEM_DIR / ACCEPTED_LICENSES_FILE


def accepted_licenses(root_config: RootConfig) -> set[str]:
    """Licence ids confirmed on this computer."""
    try:
        data = json.loads(_licenses_path(root_config).read_text())
        return set(data) if isinstance(data, dict) else set()
    except Exception:
        return set()


def _accept_license(root_config: RootConfig) -> None:
    path = _licenses_path(root_config)
    try:
        data = json.loads(path.read_text())
        data = data if isinstance(data, dict) else {}
    except Exception:
        data = {}
    if LICENSE_ID in data:
        return
    data[LICENSE_ID] = {"accepted_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2))
    os.replace(tmp, path)


def license_problem(root_config_licenses: set[str]) -> str | None:
    """Why a ready-made model can't run on this computer yet, or None."""
    if LICENSE_ID in root_config_licenses:
        return None
    return "accept its licence on the Models page first"


# -----------------------------
# Routes
# -----------------------------

class ListPretrainedModelsRequest(BaseModel):
    pass


class PretrainedModelEntry(BaseModel):
    name: str
    title: str
    summary: str
    note: str
    size_mb: int
    license_name: str = LICENSE_NAME
    license_url: str = LICENSE_URL
    is_default: bool
    downloaded: bool
    downloading: bool
    error: str | None = None


class ListPretrainedModelsResponse(BaseModel):
    # False when the installed LP has no published models (older than 2.5.0).
    available: bool
    license_accepted: bool
    models: list[PretrainedModelEntry]
    # Why LP could not be asked (it failed to start), when that is the reason it's unavailable.
    error: str | None = None


@router.post("/app/v0/rpc/listPretrainedModels")
def list_pretrained_models(
    request: ListPretrainedModelsRequest,
    root_config: RootConfig = Depends(deps.root_config),
) -> ListPretrainedModelsResponse:
    """The ready-made models this computer can use, and whether each is downloaded."""
    info = _lp_info()
    accepted = LICENSE_ID in accepted_licenses(root_config)
    if not info.get("available"):
        return ListPretrainedModelsResponse(
            available=False, license_accepted=accepted, models=[], error=info.get("error")
        )
    names = _offered(info)
    cached = {name: _is_cached(info, name) for name in names}
    with _lock:
        # Downloaded since (by inference, another project's server): the old error is moot.
        for name in names:
            if cached[name]:
                _errors.pop(name, None)
        downloading = set(_downloading)
        errors = dict(_errors)
    models = [
        PretrainedModelEntry(
            name=name,
            title=CATALOG[name]["title"],
            summary=CATALOG[name]["summary"],
            note=CATALOG[name]["note"],
            size_mb=CATALOG[name]["size_mb"],
            is_default=name == DEFAULT_MODEL,
            downloaded=cached[name],
            downloading=name in downloading,
            error=errors.get(name),
        )
        for name in names
    ]
    return ListPretrainedModelsResponse(available=True, license_accepted=accepted, models=models)


def _is_cached(info: dict, name: str) -> bool:
    """Whether the files LP needs for ``name`` are in the Hugging Face download cache now.

    Looked up on every list (no network, no torch), since LP also downloads them by itself
    (``litpose predict`` in a copied project) and the cache can be cleared. ``info`` names
    the files and the org (LP's ``hub``); without them, or without ``huggingface_hub``,
    what LP said at start-up is the answer."""
    files = info.get("files")
    if files:
        try:
            from huggingface_hub import try_to_load_from_cache

            repo = f"{info.get('hf_org') or LP_HF_ORG}/{name}"
            return all(isinstance(try_to_load_from_cache(repo, f), str) for f in files)
        except Exception as e:
            logger.debug("Could not look in the download cache for %s: %s", name, e)
    return bool(info.get("cached", {}).get(name))


class DownloadPretrainedModelRequest(BaseModel):
    name: str
    # The user confirmed the licence in this request.
    acceptLicense: bool = False


def _require_license(root_config: RootConfig, accept: bool) -> None:
    if accept:
        _accept_license(root_config)
    elif LICENSE_ID not in accepted_licenses(root_config):
        raise HTTPException(409, f"Confirm the {LICENSE_NAME} licence first.")


def _download(name: str) -> None:
    try:
        run_lp_helper("download", name)
    except Exception as e:
        logger.warning("Download of %s failed: %s", name, e)
        with _lock:
            _errors[name] = (
                f"Could not download {CATALOG[name]['title']} from huggingface.co: "
                f"{_last_line(str(e)) or 'unknown error'}. Check the internet connection, "
                "or download it on another computer, or set HF_HOME to a folder with room."
            )
    else:
        with _lock:
            if _info is not None:
                _info.setdefault("cached", {})[name] = True
    finally:
        with _lock:
            _downloading.discard(name)


@router.post("/app/v0/rpc/downloadPretrainedModel")
def download_pretrained_model(
    request: DownloadPretrainedModelRequest,
    root_config: RootConfig = Depends(deps.root_config),
) -> dict:
    """Start downloading a ready-made model with LP, in the background."""
    _check_name(request.name)
    _require_license(root_config, request.acceptLicense)
    with _lock:
        if request.name in _downloading:
            return {"ok": True}
        _downloading.add(request.name)
        _errors.pop(request.name, None)
    threading.Thread(target=_download, args=(request.name,), daemon=True).start()
    return {"ok": True}


class AddPretrainedModelRequest(BaseModel):
    projectKey: str
    name: str
    acceptLicense: bool = False


@router.post("/app/v0/rpc/addPretrainedModel")
def add_pretrained_model(
    request: AddPretrainedModelRequest,
    root_config: RootConfig = Depends(deps.root_config),
    project_info_getter: ProjectInfoGetter = Depends(deps.project_info_getter),
) -> dict:
    """Add a ready-made model to a project: ``models/<name>/pretrained.yaml``."""
    _check_name(request.name)
    _require_license(root_config, request.acceptLicense)
    project: Project = project_info_getter(request.projectKey)
    if project.paths.model_dir is None:
        raise HTTPException(400, "Project model_dir is not configured.")
    model_dir = Path(project.paths.model_dir) / request.name
    if model_dir.exists() and read_pretrained(model_dir) != request.name:
        raise HTTPException(
            409, f"The project already has a folder named {request.name} in its models folder."
        )
    if not model_dir.exists():
        write_pretrained(model_dir, request.name)
    return {"modelRelativePath": request.name}
