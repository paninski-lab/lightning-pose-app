"""Pre-trained models published by LP (Mighty Mouse) for inference-only projects.

List the families and their sizes, confirm a licence, download, add a size to a project.
LP does the work: ``hub.known_names`` / ``hub.download`` (through ``utils/lp_hub.py``, in a
process of its own because importing LP loads torch) and ``litpose predict <name>
--output-dir`` (``routes/inference.py``). What the app adds (titles, sizes, licences,
keypoint names) is in ``pretrained_families.FAMILIES``.

A licence is confirmed once per computer, before the first download or add, and recorded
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
from collections.abc import Collection
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import datetime, timezone
from pathlib import Path

import yaml
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from litpose_app import deps, jobs
from litpose_app.datatypes import Project
from litpose_app.deps import ProjectInfoGetter
from litpose_app.pretrained_families import (
    FAMILIES,
    PretrainedFamily,
    family_of,
    size_of,
)
from litpose_app.pretrained_model import read_pretrained, write_pretrained
from litpose_app.rootconfig import RootConfig
from litpose_app.utils.predict_batch import LP_HF_ORG
from litpose_app.utils.process_tree import stop_process_tree

logger = logging.getLogger(__name__)

router = APIRouter()

ACCEPTED_LICENSES_FILE = "accepted_licenses.json"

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
# Models whose error is a keypoint mismatch found after the download (it stays).
_mismatched: set[str] = set()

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
        _mismatched.clear()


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



def _offered(info: dict) -> set[str]:
    """The registry's models that the installed LP publishes."""
    published = set(info.get("names", []))
    return {s.name for f in FAMILIES.values() for s in f.sizes if s.name in published}


def check_offered(name: str) -> PretrainedFamily:
    """The family of ``name``, or a 400 saying why it can't be used here."""
    family = family_of(name)
    if family is None:
        raise HTTPException(400, f"Unknown pre-trained model: {name}")
    info = _lp_info()
    if not info.get("available"):
        if info.get("error"):
            raise HTTPException(
                400, f"Could not ask Lightning Pose about its pre-trained models: {info['error']}"
            )
        raise HTTPException(400, "The installed Lightning Pose has no pre-trained models. "
                                 "Update Lightning Pose to 2.5.0 or later.")
    if name not in _offered(info):
        raise HTTPException(
            400, f"The installed Lightning Pose doesn't publish {name}. Update Lightning Pose."
        )
    return family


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


def _accept_license(root_config: RootConfig, license_id: str) -> None:
    path = _licenses_path(root_config)
    try:
        data = json.loads(path.read_text())
        data = data if isinstance(data, dict) else {}
    except Exception:
        data = {}
    if license_id in data:
        return
    data[license_id] = {"accepted_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2))
    os.replace(tmp, path)


def license_problem(name: str, accepted: Collection[str]) -> str | None:
    """Why the published model ``name`` can't run on this computer yet, or None."""
    family = family_of(name)
    if family is None:
        return f"{name} is not a pre-trained model this version of the app knows"
    if family.license_id in accepted:
        return None
    return f"confirm the {family.license_name} licence on the Models page first"


def require_license(root_config: RootConfig, family: PretrainedFamily, accept: bool) -> None:
    """Record the licence when ``accept``; otherwise a 409 unless it was confirmed before."""
    if accept:
        _accept_license(root_config, family.license_id)
    elif family.license_id not in accepted_licenses(root_config):
        raise HTTPException(409, f"Confirm the {family.license_name} licence first.")


# -----------------------------
# Download
# -----------------------------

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


def keypoint_mismatch(name: str, downloaded: Path) -> str | None:
    """Why the downloaded model's keypoints differ from the registry's, or None.

    A project's keypoint names come from the registry before anything is downloaded; LP's
    own ``config.yaml`` is the truth. No config there (or unreadable): nothing to compare."""
    family = family_of(name)
    try:
        config = yaml.safe_load((Path(downloaded) / "config.yaml").read_text()) or {}
        names = config.get("data", {}).get("keypoint_names")
    except Exception:
        return None
    if family is None or not isinstance(names, list):
        return None
    if tuple(names) == family.keypoint_names:
        return None
    return (
        f"{name} from Lightning Pose predicts other keypoints than this app expects for "
        f"{family.title} ({len(names)} instead of {len(family.keypoint_names)}, or another "
        "order). Update Lightning Pose App."
    )


def cached_keypoint_mismatch(name: str) -> str | None:
    """``keypoint_mismatch`` for LP's ``config.yaml`` of ``name`` in the Hugging Face download
    cache, or None when it isn't there (or ``huggingface_hub`` isn't installed).

    Read from disk on each call (no torch, no network), so it holds after a server restart
    and for weights that ``litpose predict`` downloaded by itself in a copied project."""
    try:
        from huggingface_hub import try_to_load_from_cache

        org = (_info or {}).get("hf_org") or LP_HF_ORG
        path = try_to_load_from_cache(f"{org}/{name}", "config.yaml")
    except Exception as e:
        logger.debug("Could not look in the download cache for %s: %s", name, e)
        return None
    if not isinstance(path, str):
        return None
    return keypoint_mismatch(name, Path(path).parent)


def _title(name: str) -> str:
    """``Mighty Mouse (Small)`` for a published name the registry knows."""
    size = size_of(name)
    family = family_of(name)
    return f"{family.title} ({size.label})" if size and family else name


def _download(name: str, job_id: str) -> None:
    error: str | None = None
    try:
        result = run_lp_helper("download", name)
    except Exception as e:
        logger.warning("Download of %s failed: %s", name, e)
        error = (
            f"Could not download {_title(name)} from huggingface.co: "
            f"{_last_line(str(e)) or 'unknown error'}. Check the internet connection, "
            "or download it on another computer, or set HF_HOME to a folder with room."
        )
        with _lock:
            _errors[name] = error
    else:
        problem = keypoint_mismatch(name, Path(result.get("path") or ""))
        with _lock:
            if problem:
                _errors[name] = problem
                _mismatched.add(name)
            if _info is not None:
                _info.setdefault("cached", {})[name] = True
    finally:
        with _lock:
            _downloading.discard(name)
        # The weights are on disk either way when it didn't fail; a keypoint mismatch is
        # shown on the Models page and stops inference, not the download.
        if error:
            jobs.finish(job_id, jobs.JobState.FAILED, error)
        else:
            jobs.finish(job_id)


def start_download(name: str, project_key: str | None = None) -> None:
    """Download ``name`` with LP in the background, unless it is downloading already.

    Listed on the Jobs screen while it runs (``project_key``: the project it was added
    to, when there is one). It can't be stopped there."""
    with _lock:
        if name in _downloading:
            return
        _downloading.add(name)
        _errors.pop(name, None)
        _mismatched.discard(name)
    job_id = jobs.register(
        jobs.new_id(jobs.JobKind.DOWNLOAD),
        jobs.JobKind.DOWNLOAD,
        project_key=project_key,
        model=name,
        inputs=f"{_title(name)} from huggingface.co",
    )
    threading.Thread(target=_download, args=(name, job_id), daemon=True).start()


def start_download_unless_cached(name: str, project_key: str | None = None) -> None:
    if not _is_cached(_lp_info(), name):
        start_download(name, project_key)


def check_folder_free(model_base: Path, name: str) -> None:
    """A 409 when ``<model_dir>/<name>`` exists and is something other than that model."""
    model_dir = Path(model_base) / name
    if model_dir.exists() and read_pretrained(model_dir) != name:
        raise HTTPException(
            409, f"The project already has a folder named {name} in its models folder."
        )


def add_to_project(model_base: Path, name: str) -> str:
    """Write ``<model_dir>/<name>/pretrained.yaml``; return its folder relative to model_dir."""
    check_folder_free(model_base, name)
    model_dir = Path(model_base) / name
    if not model_dir.exists():
        write_pretrained(model_dir, name)
    return name


# -----------------------------
# Routes
# -----------------------------

class ListPretrainedFamiliesRequest(BaseModel):
    # With a project: only its family, and which sizes the project holds.
    projectKey: str | None = None


class PretrainedSizeEntry(BaseModel):
    name: str
    label: str
    note: str
    size_mb: int
    is_default: bool
    # The installed LP publishes it (else it can't be added).
    offered: bool
    downloaded: bool
    downloading: bool
    in_project: bool = False
    error: str | None = None


class PretrainedFamilyEntry(BaseModel):
    id: str
    title: str
    summary: str
    license_id: str
    license_name: str
    license_url: str
    license_accepted: bool
    keypoint_names: list[str]
    single_view: bool
    sizes: list[PretrainedSizeEntry]


class ListPretrainedFamiliesResponse(BaseModel):
    # False when LP has no published models (older than 2.5.0) or could not be asked.
    available: bool
    families: list[PretrainedFamilyEntry]
    # Why LP could not be asked (it failed to start), when that is the reason it's unavailable.
    error: str | None = None


@router.post("/app/v0/rpc/listPretrainedFamilies")
def list_pretrained_families(
    request: ListPretrainedFamiliesRequest,
    root_config: RootConfig = Depends(deps.root_config),
    project_info_getter: ProjectInfoGetter = Depends(deps.project_info_getter),
) -> ListPretrainedFamiliesResponse:
    """The pre-trained families, each size's download state, and the licences confirmed here.

    The registry is listed even when LP can't be asked (``available`` false), so the Create
    project dialog can show the keypoints; nothing can be added or downloaded then."""
    families = list(FAMILIES.values())
    in_project: set[str] = set()
    if request.projectKey is not None:
        project: Project = project_info_getter(request.projectKey)
        family_id = project.config.pretrained
        families = [f for f in families if f.id == family_id]
        model_base = Path(project.paths.model_dir)
        in_project = {
            s.name for f in families for s in f.sizes
            if read_pretrained(model_base / s.name) == s.name
        }

    info = _lp_info()
    available = bool(info.get("available"))
    offered = _offered(info) if available else set()
    accepted = accepted_licenses(root_config)
    cached = {s.name: available and _is_cached(info, s.name) for f in families for s in f.sizes}
    # Looked up each time: a restart forgets what the download found.
    mismatched = {
        name: problem for name in cached if (problem := cached_keypoint_mismatch(name))
    }
    with _lock:
        # Downloaded since (by inference, another server): an old download error is moot,
        # but a keypoint mismatch found after the download stays.
        for name, is_cached in cached.items():
            if is_cached and name not in _mismatched:
                _errors.pop(name, None)
        downloading = set(_downloading)
        errors = dict(_errors)

    entries = [
        PretrainedFamilyEntry(
            id=f.id,
            title=f.title,
            summary=f.summary,
            license_id=f.license_id,
            license_name=f.license_name,
            license_url=f.license_url,
            license_accepted=f.license_id in accepted,
            keypoint_names=list(f.keypoint_names),
            single_view=f.single_view,
            sizes=[
                PretrainedSizeEntry(
                    name=s.name,
                    label=s.label,
                    note=s.note,
                    size_mb=s.size_mb,
                    is_default=i == 0,
                    offered=s.name in offered,
                    downloaded=cached[s.name],
                    downloading=s.name in downloading,
                    in_project=s.name in in_project,
                    error=mismatched.get(s.name) or errors.get(s.name),
                )
                for i, s in enumerate(f.sizes)
            ],
        )
        for f in families
    ]
    return ListPretrainedFamiliesResponse(
        available=available, families=entries, error=None if available else info.get("error")
    )


class DownloadPretrainedModelRequest(BaseModel):
    name: str
    # The user confirmed the licence in this request.
    acceptLicense: bool = False


@router.post("/app/v0/rpc/downloadPretrainedModel")
def download_pretrained_model(
    request: DownloadPretrainedModelRequest,
    root_config: RootConfig = Depends(deps.root_config),
) -> dict:
    """Start downloading a pre-trained model with LP, in the background (also a retry)."""
    family = check_offered(request.name)
    require_license(root_config, family, request.acceptLicense)
    start_download(request.name)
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
    """Add a size of the project's family: ``models/<name>/pretrained.yaml``, and download it
    if it isn't downloaded yet. Only an inference-only project of that family takes it."""
    project: Project = project_info_getter(request.projectKey)
    family = family_of(request.name)
    if project.config.pretrained is None:
        raise HTTPException(
            400, "Pre-trained models are for inference-only projects. Create one from the "
                 "Projects page: New Project, Inference only."
        )
    if family is None or family.id != project.config.pretrained:
        raise HTTPException(400, f"{request.name} is not a model of this project's family.")
    check_offered(request.name)
    require_license(root_config, family, request.acceptLicense)
    if project.paths.model_dir is None:
        raise HTTPException(400, "Project model_dir is not configured.")
    relative = add_to_project(Path(project.paths.model_dir), request.name)
    start_download_unless_cached(request.name, request.projectKey)
    return {"modelRelativePath": relative}
