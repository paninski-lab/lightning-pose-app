"""RPC endpoints for model inference: start, cancel, stream, and resolve inference tasks."""

from __future__ import annotations

import copy
import json
import logging
import math
import os
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Collection, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path

import psutil
import yaml
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .. import cropzoom, deps, jobs
from ..calibration_paths import calibration_for_session
from ..datatypes import Project
from ..deps import ProjectInfoGetter
from ..ignored_video_dirs import ignored_video_dirs
from ..paths.project_videos import iter_project_mp4s
from ..pretrained_families import size_of
from ..pretrained_model import read_pretrained
from ..rootconfig import RootConfig
from ..session_view import session_of
from ..utils import predict_batch
from ..utils.gpu_lock import gpu_lock_blocking, read_gpu_task
from ..utils.process_tree import stop_process_tree
from .pretrained import accepted_licenses, cached_keypoint_mismatch, license_problem
from .validate_files import calibration_file_issues

logger = logging.getLogger(__name__)
router = APIRouter()


# -----------------------------
# Singletons
# -----------------------------
_executor: ThreadPoolExecutor | None = None
_status_lock = threading.RLock()
_futures_by_task: dict[str, Future] = {}
_active_procs_by_task: dict[str, subprocess.Popen] = {}
_cancel_requests: set = set()


def get_executor() -> ThreadPoolExecutor:
    """Return (creating if needed) the module-level thread pool for inference tasks."""
    global _executor
    if _executor is None:
        cpu = os.cpu_count() or 2
        workers = max(1, math.ceil(cpu / 10))
        _executor = ThreadPoolExecutor(
            max_workers=workers, thread_name_prefix="model-infer"
        )
    return _executor  # type: ignore


# -----------------------------
# Status tracking
# -----------------------------

class InferenceStatus(str):
    """String constants for inference task lifecycle states."""

    PENDING = "PENDING"
    WAITING = "WAITING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


@dataclass
class InferenceTaskStatus:
    """Mutable in-memory state for one inference task."""
    taskId: str
    status: str = InferenceStatus.PENDING
    completed: int | None = None
    total: int | None = None
    error: str | None = None
    message: str | None = None
    logs: list[str] = field(default_factory=list)


_status_by_task: dict[str, InferenceTaskStatus] = {}
# Ordered list of task IDs so we can find the most recent one
_task_id_order: list[str] = []


def _get_or_create_status_nolock(task_id: str) -> InferenceTaskStatus:
    """Return the live status object for task_id, creating it if absent. Caller must hold _status_lock."""
    s = _status_by_task.get(task_id)
    if s is None:
        s = InferenceTaskStatus(taskId=task_id)
        _status_by_task[task_id] = s
        _task_id_order.append(task_id)
    return s


def get_or_create_status(task_id: str) -> InferenceTaskStatus:
    """Return a deep-copy snapshot of the status for task_id (thread-safe)."""
    with _status_lock:
        s = _get_or_create_status_nolock(task_id)
    return copy.deepcopy(s)


# Inference status → Jobs screen state.
_JOB_STATE = {
    "PENDING": jobs.JobState.WAITING,
    "WAITING": jobs.JobState.WAITING,
    "RUNNING": jobs.JobState.RUNNING,
    "COMPLETED": jobs.JobState.COMPLETED,
    "FAILED": jobs.JobState.FAILED,
    "CANCELLED": jobs.JobState.STOPPED,
}


def set_status(task_id: str, **kwargs) -> None:
    """Update fields on the task's InferenceTaskStatus in-place (thread-safe), and on its
    row in the Jobs screen."""
    with _status_lock:
        st = _get_or_create_status_nolock(task_id)
        for k, v in kwargs.items():
            setattr(st, k, v)
        job_fields = {k: v for k, v in kwargs.items() if k in ("completed", "total", "message", "error")}
        if "status" in kwargs:
            job_fields["state"] = _JOB_STATE[kwargs["status"]]
        jobs.update(task_id, **job_fields)


def _status_snapshot_dict(task_id: str) -> dict:
    """Return a JSON-serializable dict of the current status plus all accumulated log lines."""
    st = get_or_create_status(task_id)
    d = asdict(st)
    # Hydrate logs from the log buffer (status object doesn't store them)
    d["logs"] = _get_logs(task_id)
    return d


def _stream_sse_sync(gen: Iterator[dict]) -> Iterator[str]:
    """Wrap a dict generator as SSE-formatted text/event-stream chunks."""
    for payload in gen:
        data = json.dumps(payload)
        yield f"data: {data}\n\n"


# -----------------------------
# Log buffer
# -----------------------------

_logs_by_task: dict[str, list[str]] = {}
_logs_lock = threading.RLock()


def _append_log(task_id: str, line: str) -> None:
    """Append one log line to the in-memory log buffer for task_id (thread-safe)."""
    with _logs_lock:
        _logs_by_task.setdefault(task_id, []).append(line)


def _get_logs(task_id: str, from_offset: int = 0) -> list[str]:
    """Return log lines for task_id starting at from_offset (thread-safe)."""
    with _logs_lock:
        return list(_logs_by_task.get(task_id, [])[from_offset:])


# -----------------------------
# Subprocess helper
# -----------------------------

def _run_subprocess_with_logging(task_id: str, cmd: list[str], cwd: str | None = None) -> int:
    """Run a subprocess, capturing stdout/stderr into the task log buffer. Returns exit code."""
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    with _status_lock:
        _active_procs_by_task[task_id] = proc

    def _reader(pipe, prefix: str) -> None:
        """Read lines from pipe and append each to the task log buffer."""
        for line in iter(pipe.readline, ''):
            stripped = line.rstrip('\n')
            if stripped:
                _append_log(task_id, f"{prefix}{stripped}")
        pipe.close()

    t_out = threading.Thread(target=_reader, args=(proc.stdout, ''), daemon=True)
    t_err = threading.Thread(target=_reader, args=(proc.stderr, '[stderr] '), daemon=True)
    t_out.start()
    t_err.start()
    try:
        ret = proc.wait()
    finally:
        with _status_lock:
            _active_procs_by_task.pop(task_id, None)
    t_out.join()
    t_err.join()
    return ret


# -----------------------------
# Plan data structures
# -----------------------------

@dataclass
class InferStep:
    """One (model, session) inference step in an ordered execution plan."""

    kind: str  # 'normal', 'member', 'eks'
    model_dir: Path
    session: str
    video_paths: list[Path]
    member_of: Path | None = None          # parent EKS model dir, for kind='member'
    member_dirs: list[Path] = field(default_factory=list)   # for kind='eks'
    ensemble_config: dict = field(default_factory=dict)     # for kind='member' and 'eks'
    calibration: Path | None = None        # for nonlinear kind='eks'; None when the session has none
    predict_args: list[str] = field(default_factory=list)  # --detector ... for a crop-and-zoom model
    pretrained_name: str | None = None     # a pre-trained model: LP's published name to run


@dataclass
class InferPlan:
    """The full ordered list of inference steps and a count of already-done skipped pairs."""
    steps: list[InferStep]
    skipped_count: int
    # Models that can't run now, with the reason (a crop-and-zoom model's detector isn't ready).
    blocked: list[str] = field(default_factory=list)


# -----------------------------
# Session / video helpers
# -----------------------------

def _derive_sessions(video_paths: list[Path], view_names: list[str]) -> list[str]:
    """Unique sessions of ``video_paths``, in order (see ``session_view.session_of``)."""
    sessions: list[str] = []
    seen: set = set()
    for vp in video_paths:
        session = session_of(vp.stem, view_names)
        if session not in seen:
            seen.add(session)
            sessions.append(session)
    return sessions


def _session_to_videos(
    data_dir: Path,
    view_names: list[str],
    ignored: Collection[str] | None = None,
) -> dict[str, list[Path]]:
    """Map session name → list of video paths by globbing data_dir."""
    result: dict[str, list[Path]] = {}
    for vp in iter_project_mp4s(data_dir, ignored):
        session = session_of(vp.stem, view_names)
        result.setdefault(session, []).append(vp)
    return result


def _all_view_preds_exist(model_dir: Path, session: str, view_names: list[str]) -> bool:
    """Return True if all expected prediction CSVs already exist for this model/session."""
    preds_dir = model_dir / "video_preds"
    if view_names:
        return all((preds_dir / f"{session}_{cam}.csv").exists() for cam in view_names)
    return (preds_dir / f"{session}.csv").exists()


def _is_model_completed(model_dir: Path) -> bool:
    """Return True if the model is marked as COMPLETED in its train_status.json."""
    # A pre-trained model has nothing to train.
    if read_pretrained(model_dir) is not None:
        return True
    status_path = model_dir / "train_status.json"
    if status_path.is_file():
        try:
            status = json.loads(status_path.read_text())
            return status.get("status") == "COMPLETED"
        except Exception:
            return False
    # EKS models don't have train_status.json, but they are considered "completed" if ensemble.yaml exists
    if (model_dir / "ensemble.yaml").is_file():
        return True
    return False


# -----------------------------
# Plan builder
# -----------------------------

def _build_infer_plan(
    project: Project,
    model_relative_paths: list[str],
    sessions: list[str],
    video_relative_paths: list[str] | None = None,
    force: bool = False,
    accepted_licenses: Collection[str] = frozenset(),
) -> InferPlan:
    """
    Build an ordered, skip-filtered list of inference steps.

    If video_relative_paths is provided, sessions are derived from those paths.
    If sessions == ["all"], all videos in data_dir are discovered.
    Otherwise sessions is treated as a list of session names.
    """
    view_names: list[str] = list(project.config.view_names or [])
    model_base = Path(project.paths.model_dir)
    data_base = Path(project.paths.data_dir)

    # Resolve models into normal and EKS
    normal_model_dirs: list[Path] = []
    eks_models: list[tuple] = []  # (model_dir, ensemble_config)

    for rel in model_relative_paths:
        model_dir = (model_base / rel).resolve()
        ensemble_path = model_dir / "ensemble.yaml"
        if ensemble_path.is_file():
            try:
                ensemble_config = yaml.safe_load(ensemble_path.read_text()) or {}
            except Exception:
                ensemble_config = {}
            eks_models.append((model_dir, ensemble_config))
        else:
            normal_model_dirs.append(model_dir)

    # Compute session → video paths mapping
    ignored = set(ignored_video_dirs(project.project_key))
    if video_relative_paths:
        explicit_videos = []
        for rel in video_relative_paths:
            if Path(rel).parts and Path(rel).parts[0] in ignored:
                continue
            explicit_videos.append((data_base / rel).resolve())
        target_sessions = _derive_sessions(explicit_videos, view_names)
        sess_to_vids: dict[str, list[Path]] = {}
        for vp in explicit_videos:
            sess_to_vids.setdefault(session_of(vp.stem, view_names), []).append(vp)
    else:
        sess_to_vids = _session_to_videos(
            data_base, view_names, ignored_video_dirs(project.project_key)
        )
        target_sessions = list(sess_to_vids.keys()) if sessions == ["all"] else sessions

    steps: list[InferStep] = []
    skipped_count = 0
    seen_member_keys: set = set()
    blocked: list[str] = []

    def predict_args(model_dir: Path) -> list[str] | None:
        """``--detector ...`` for a crop-and-zoom model, ``--output-dir`` for a pre-trained one;
        None (with a reason) when it can't run."""
        if (name := read_pretrained(model_dir)) is not None:
            # Only the fixed names this app offers: not LP's moving alias, not a newer model
            # whose licence this app has never shown.
            # And not one whose downloaded keypoints differ from the project's.
            problem = license_problem(name, accepted_licenses) or cached_keypoint_mismatch(name)
            if problem:
                if (line := f"{model_dir.name} skipped: {problem}") not in blocked:
                    blocked.append(line)
                return None
            # Absolute: predict runs inside the model folder.
            return ["--output-dir", str(Path(model_dir).resolve())]
        try:
            cz = cropzoom.read_cropzoom(model_dir)
            problem = cz and cropzoom.detector_problem(model_base, cz.detector)
        except Exception as e:
            cz, problem = None, f"{cropzoom.CROPZOOM_FILE} could not be read ({e})"
        if problem:
            if (line := f"{model_dir.name} skipped: {problem}") not in blocked:
                blocked.append(line)
            return None
        return cz.predict_args(model_base / cz.detector) if cz else []

    # Pass 1: normal models
    for model_dir in normal_model_dirs:
        if not _is_model_completed(model_dir) or (args := predict_args(model_dir)) is None:
            continue
        for session in target_sessions:
            if (
                not force
                and _all_view_preds_exist(model_dir, session, view_names)
            ):
                skipped_count += 1
            else:
                steps.append(InferStep(
                    kind="normal",
                    model_dir=model_dir,
                    session=session,
                    video_paths=sess_to_vids.get(session, []),
                    predict_args=args,
                    pretrained_name=read_pretrained(model_dir),
                ))

    # Pass 1 (continued): member models required by EKS models
    for eks_model_dir, ensemble_config in eks_models:
        ens_views: list[str] = ensemble_config.get("view_names", view_names)
        members = ensemble_config.get("members", [])
        member_dirs = [(model_base / m["id"]).resolve() for m in members]

        for session in target_sessions:
            for member_dir in member_dirs:
                if not _is_model_completed(member_dir):
                    continue
                if read_pretrained(member_dir) is not None:
                    # createEksModel refuses this; only a hand-edited ensemble.yaml gets here.
                    line = f"{member_dir.name} skipped: a pre-trained model can't be an EKS member"
                    if line not in blocked:
                        blocked.append(line)
                    continue
                if (member_args := predict_args(member_dir)) is None:
                    continue
                key = (member_dir, session)
                if key in seen_member_keys:
                    continue
                seen_member_keys.add(key)
                if (
                    not force
                    and _all_view_preds_exist(member_dir, session, ens_views)
                ):
                    skipped_count += 1
                else:
                    steps.append(InferStep(
                        kind="member",
                        model_dir=member_dir,
                        session=session,
                        video_paths=sess_to_vids.get(session, []),
                        member_of=eks_model_dir,
                        ensemble_config=ensemble_config,
                        predict_args=member_args,
                    ))

    # Pass 2: EKS smoother steps
    for eks_model_dir, ensemble_config in eks_models:
        if not _is_model_completed(eks_model_dir):
            continue
        ens_views = ensemble_config.get("view_names", view_names)
        members = ensemble_config.get("members", [])
        member_dirs = [(model_base / m["id"]).resolve() for m in members]

        for session in target_sessions:
            if (
                not force
                and _all_view_preds_exist(eks_model_dir, session, ens_views)
            ):
                skipped_count += 1
            else:
                calibration = (
                    calibration_for_session(data_base, session)
                    if _is_nonlinear(ensemble_config)
                    else None
                )
                steps.append(InferStep(
                    kind="eks",
                    model_dir=eks_model_dir,
                    session=session,
                    video_paths=sess_to_vids.get(session, []),
                    member_dirs=member_dirs,
                    ensemble_config=ensemble_config,
                    calibration=calibration,
                ))

    return InferPlan(steps=steps, skipped_count=skipped_count, blocked=blocked)


# -----------------------------
# Execution
# -----------------------------

def _is_nonlinear(ensemble_config: dict) -> bool:
    """Whether an EKS model uses the nonlinear (calibrated) smoother. Older ensemble.yaml files are linear."""
    return ensemble_config.get("smoother", "linear") == "nonlinear"


def _eks_input_files(step: InferStep) -> list[Path]:
    """Member prediction CSVs for one EKS step: member × view, or one per member for single-view."""
    view_names: list[str] = step.ensemble_config.get("view_names", [])
    files: list[Path] = []
    for member_dir in step.member_dirs:
        preds = member_dir / "video_preds"
        if view_names:
            files.extend(preds / f"{step.session}_{cam}.csv" for cam in view_names)
        else:
            files.append(preds / f"{step.session}.csv")
    return files


def _eks_command(step: InferStep, input_files: list[Path]) -> list[str]:
    """The run_eks.py command line for one EKS step."""
    ensemble_config = step.ensemble_config
    view_names: list[str] = ensemble_config.get("view_names", [])
    smooth_param: float = ensemble_config.get("smooth_param", 1000.0)
    quantile_keep_pca: float = ensemble_config.get("quantile_keep_pca", 50.0)
    eks_script = Path(__file__).parent.parent / "scripts" / "run_eks.py"

    cmd = [
        sys.executable, str(eks_script),
        "--save_dir", str(step.model_dir / "video_preds"),
        "--smooth_param", str(smooth_param),
        "--quantile_keep_pca", str(quantile_keep_pca),
    ]
    if view_names:
        cmd += ["--camera_names", *view_names]
    if step.calibration is not None:
        cmd += [
            "--calibration", str(step.calibration),
            "--save_3d_dir", str(step.model_dir / "video_preds_3d"),
        ]
    cmd += ["--input_files", *[str(f) for f in input_files]]
    return cmd


class _EksResult:
    """Outcome of one EKS step."""

    OK = "ok"
    FAILED = "failed"
    NO_CALIBRATION = "no_calibration"


def _run_eks_step(task_id: str, step: InferStep) -> str:
    """Run EKS smoother for a single (model, session) pair. Returns an ``_EksResult`` value."""
    if _is_nonlinear(step.ensemble_config) and step.calibration is None:
        _append_log(
            task_id,
            f"[warning] Nonlinear EKS skipped {step.session}: no calibrations/{step.session}.toml "
            "and no calibration.toml",
        )
        return _EksResult.NO_CALIBRATION

    if step.calibration is not None:
        # EKS takes the cameras in file order without checking names; LP refuses a mismatch.
        issues = calibration_file_issues(
            step.calibration, step.ensemble_config.get("view_names", [])
        )
        if issues:
            _append_log(
                task_id,
                f"[error] Nonlinear EKS on {step.session}: {step.calibration.name}: {issues[0]}",
            )
            return _EksResult.FAILED

    input_files = _eks_input_files(step)
    for pred_file in input_files:
        if not pred_file.exists():
            _append_log(task_id, f"[error] Missing prediction file: {pred_file}")
            return _EksResult.FAILED

    (step.model_dir / "video_preds").mkdir(parents=True, exist_ok=True)
    ret = _run_subprocess_with_logging(task_id, _eks_command(step, input_files))
    if ret != 0:
        _append_log(task_id, f"[error] EKS smoother failed for {step.model_dir.name} on {step.session}")
        return _EksResult.FAILED
    return _EksResult.OK


def _start_batch_inference_background(
    task_id: str, plan: InferPlan, project_key: str, frames_at_a_time: int | None = None
) -> Future:
    """Submit the inference plan to the thread pool, acquiring the GPU lock before each run."""
    with _status_lock:
        fut = _futures_by_task.get(task_id)
        if fut is not None and not fut.done():
            return fut

    steps = plan.steps
    total = len(steps)
    jobs.register(
        task_id,
        jobs.JobKind.INFERENCE,
        project_key=project_key,
        model=_plan_models(steps),
        inputs=_plan_inputs(steps),
        state=jobs.JobState.WAITING,
        unit="steps",
        stop=lambda: cancel_inference_task(task_id),
    )
    set_status(task_id, status=InferenceStatus.WAITING, completed=0, total=total, error=None)

    def _run() -> None:
        """Acquire the GPU lock and execute all inference steps for this task."""
        try:
            with gpu_lock_blocking("inference", task_id, project_key=project_key):
                with _status_lock:
                    if task_id in _cancel_requests:
                        return
                set_status(task_id, status=InferenceStatus.RUNNING)
                for line in plan.blocked:
                    _append_log(task_id, f"[warning] {line}")
                _run_steps(task_id, steps, total, frames_at_a_time)
        except Exception as e:
            with _status_lock:
                if task_id in _cancel_requests:
                    return
            set_status(task_id, status=InferenceStatus.FAILED, error=f"Exception: {e}")
            _append_log(task_id, f"[error] Exception: {e}")

    future = get_executor().submit(_run)
    with _status_lock:
        _futures_by_task[task_id] = future
    return future


def _plan_models(steps: list[InferStep]) -> str | None:
    """The models a plan runs, as the user chose them (an EKS model, not its members)."""
    names: list[str] = []
    for step in steps:
        name = (step.member_of or step.model_dir).name
        if name not in names:
            names.append(name)
    return ", ".join(names) or None


def _plan_inputs(steps: list[InferStep]) -> str | None:
    """How many videos and sessions a plan reads, e.g. "4 videos (2 sessions)"."""
    videos = {p for step in steps for p in step.video_paths}
    sessions = {step.session for step in steps}
    if not sessions:
        return None
    v = f"{len(videos)} video{'s' if len(videos) != 1 else ''}"
    return f"{v} ({len(sessions)} session{'s' if len(sessions) != 1 else ''})"


def _is_cancelled(task_id: str) -> bool:
    """Return True if a cancel request has been registered for task_id."""
    with _status_lock:
        return task_id in _cancel_requests


def _predict_command(
    step: InferStep, accelerator: str, frames_at_a_time: int | None = None
) -> list[str]:
    """``litpose predict`` (through the batch-size wrapper) for a normal or member step.

    A pre-trained model runs by its published name, with ``--output-dir`` (in
    ``step.predict_args``) pointing at its folder in the project. ``accelerator`` is the
    server's answer, so the wrapper doesn't import torch to ask again; ``frames_at_a_time``
    is where predict starts (the wrapper still halves it on a memory error).
    """
    predict_wrapper = Path(__file__).parent.parent / "utils" / "inference" / "predict_wrapper.py"
    cmd = [
        sys.executable, str(predict_wrapper),
        step.pretrained_name or str(step.model_dir),
        # Absolute: a pre-trained model runs inside its own folder (_predict_cwd).
        *[str(Path(p).resolve()) for p in step.video_paths],
        "--skip_viz",
        *step.predict_args,
        "--accelerator", accelerator,
    ]
    if frames_at_a_time is not None:
        cmd += ["--initial_batch_size", str(frames_at_a_time)]
    return cmd


def _predict_cwd(step: InferStep) -> str | None:
    """Where to run ``litpose predict``. LP takes an existing folder over a published name, so a
    pre-trained model runs inside its own project folder, which never holds a folder of its name."""
    return str(step.model_dir) if step.pretrained_name else None


def _run_steps(
    task_id: str, steps: list[InferStep], total: int, frames_at_a_time: int | None = None
) -> None:
    """Execute each inference step in order, logging progress and collecting errors.

    ``frames_at_a_time`` is where every predict starts (the wrapper still halves it on a
    memory error); without it each model starts at its automatic value.
    """
    errors: list[str] = []
    accelerator: str | None = None
    # Nonlinear EKS model name → sessions it skipped for lack of a calibration file.
    no_calibration: dict[str, list[str]] = {}
    for i, step in enumerate(steps):
        if _is_cancelled(task_id):
            return

        msg = (
            f"Step {i + 1}/{total}: {step.kind} — "
            f"{step.model_dir.name} on {step.session}"
        )
        set_status(task_id, message=msg)
        _append_log(task_id, f"=== {msg} ===")

        if step.kind in ("normal", "member"):
            # Once per run, not per step: a check that keeps failing would make
            # every step wait for it.
            if accelerator is None:
                accelerator = server_accelerator()
            ret = _run_subprocess_with_logging(
                task_id, _predict_command(step, accelerator, frames_at_a_time), _predict_cwd(step)
            )
            if ret != 0:
                if _is_cancelled(task_id):
                    return
                err_msg = (
                    f"litpose predict failed for {step.model_dir.name} "
                    f"on {step.session}"
                )
                _append_log(task_id, f"[error] {err_msg}")
                errors.append(err_msg)
        else:
            result = _run_eks_step(task_id, step)
            if result == _EksResult.NO_CALIBRATION:
                no_calibration.setdefault(step.model_dir.name, []).append(step.session)
            elif result == _EksResult.FAILED:
                if _is_cancelled(task_id):
                    return
                err_msg = f"EKS smoother failed for {step.model_dir.name} on {step.session}"
                errors.append(err_msg)

        set_status(task_id, completed=i + 1)

    if _is_cancelled(task_id):
        return

    # Only set when sessions were skipped, so the last step message stays otherwise.
    final: dict = {}
    if no_calibration:
        _append_log(
            task_id,
            "=== Nonlinear EKS did not run on these sessions: no calibrations/<session>.toml "
            "and no calibration.toml ===",
        )
        for model_name, skipped in no_calibration.items():
            _append_log(task_id, f"{model_name}: {', '.join(skipped)}")
        count = sum(len(v) for v in no_calibration.values())
        final["message"] = (
            f"Nonlinear EKS skipped {count} session{'s' if count != 1 else ''} "
            "with no calibration (listed at the end of the log)"
        )

    if errors:
        summary = f"{len(errors)} steps failed: " + "; ".join(errors[:3])
        if len(errors) > 3:
            summary += " ..."
        set_status(
            task_id,
            status=InferenceStatus.COMPLETED,
            completed=total,
            error=summary,
            **final,
        )
        _append_log(task_id, f"=== Inference completed with {len(errors)} errors ===")
    else:
        set_status(
            task_id,
            status=InferenceStatus.COMPLETED,
            completed=total,
            **final,
        )
        _append_log(task_id, "=== Inference completed ===")


# -----------------------------
# Request / response models
# -----------------------------

class InferTaskRequest(BaseModel):
    """Request to start a background inference task over one or more models and sessions."""

    projectKey: str
    models: list[str]
    sessions: list[str]
    videoRelativePaths: list[str] = []
    force: bool = False
    # "Frames at a time" from Run inference; None: each model's automatic value.
    framesAtATime: int | None = Field(default=None, ge=1)


class ResolveRequest(BaseModel):
    """Request to preview which inference steps would be executed without running them."""

    projectKey: str
    models: list[str]
    sessions: list[str]
    videoRelativePaths: list[str] = []


# -----------------------------
# Validation helper
# -----------------------------

def _validate_model_paths(project: Project, model_relative_paths: list[str]) -> None:
    """Raise HTTP 400/404 if any relative model path is invalid or its directory is missing."""
    if project.paths.model_dir is None:
        raise HTTPException(status_code=400, detail="Project model_dir is not configured.")
    model_base = Path(project.paths.model_dir)
    for rel in model_relative_paths:
        model_dir = (model_base / rel).resolve()
        try:
            model_dir.relative_to(model_base)
        except Exception:
            raise HTTPException(status_code=400, detail=f"Invalid model path: {rel}")
        if not model_dir.exists():
            raise HTTPException(status_code=404, detail=f"Model directory not found: {rel}")


# -----------------------------
# Routes
# -----------------------------

@router.post("/app/v0/inference/task")
def start_inference_task(
    req: InferTaskRequest,
    project_info_getter: ProjectInfoGetter = Depends(deps.project_info_getter),
    root_config: RootConfig = Depends(deps.root_config),
) -> dict:
    """Start a background inference task and return its task ID."""
    project: Project = project_info_getter(req.projectKey)
    _validate_model_paths(project, req.models)

    plan = _build_infer_plan(
        project,
        req.models,
        req.sessions,
        video_relative_paths=req.videoRelativePaths or None,
        force=req.force,
        accepted_licenses=accepted_licenses(root_config),
    )
    task_id = str(uuid.uuid4())
    _start_batch_inference_background(task_id, plan, req.projectKey, req.framesAtATime)
    return {"taskId": task_id, "status": "ACCEPTED"}


@router.post("/app/v0/inference/task/{taskId}/cancel")
def cancel_inference_task(taskId: str) -> dict:
    """Cancel a running or waiting inference task."""
    with _status_lock:
        st = _status_by_task.get(taskId)
        terminal = {InferenceStatus.COMPLETED, InferenceStatus.FAILED, InferenceStatus.CANCELLED}
        if st is None or st.status in terminal:
            return {"ok": True}
        _cancel_requests.add(taskId)
        st.status = InferenceStatus.CANCELLED
        jobs.finish(taskId, jobs.JobState.STOPPED)
        proc = _active_procs_by_task.get(taskId)
        # Pin the helper's identity (PID and start time) while it still runs, so a PID
        # the OS hands to another process after the helper exits is never signalled.
        target = _running_process(proc)
    if target is not None:
        # Stop the wrapper and the litpose predict it started (#223).
        stop_process_tree(target)
    return {"ok": True}


def _running_process(proc: subprocess.Popen | None) -> psutil.Process | None:
    """The psutil handle of a helper that has not exited, else None."""
    if proc is None or proc.poll() is not None:
        return None
    try:
        return psutil.Process(proc.pid)
    except psutil.NoSuchProcess:
        return None


def cancel_all_inference_tasks() -> None:
    """Cancel every unfinished inference task and stop its processes (server shutdown)."""
    with _status_lock:
        task_ids = list(_status_by_task)
    for task_id in task_ids:
        cancel_inference_task(task_id)


@router.get("/app/v0/inference/task/active")
def get_active_inference_task() -> dict:
    """Return the taskId of the most recent non-terminal task, or null."""
    terminal = {InferenceStatus.COMPLETED, InferenceStatus.FAILED, InferenceStatus.CANCELLED}
    with _status_lock:
        for task_id in reversed(_task_id_order):
            st = _status_by_task.get(task_id)
            if st is not None and st.status not in terminal:
                return {"taskId": task_id}
    return {"taskId": None}


@router.get("/app/v0/task/active")
def get_active_task() -> dict:
    """Return the task currently holding the GPU lock, or null."""
    task = read_gpu_task()
    if task:
        return task
    return {"taskId": None}


@router.get("/app/v0/inference/task/{taskId}")
def get_inference_task_status(taskId: str) -> dict:
    """Get the current status of an inference task, including all log lines so far."""
    return _status_snapshot_dict(taskId)


@router.get("/app/v0/inference/task/{taskId}/stream")
def stream_inference_task(taskId: str) -> StreamingResponse:
    """Stream real-time status updates and log lines for an inference task via SSE."""
    terminal = {InferenceStatus.COMPLETED, InferenceStatus.FAILED, InferenceStatus.CANCELLED}

    def poller() -> Iterator[dict]:
        """Yield status and log SSE events until the task reaches a terminal state."""
        log_offset = 0
        last_snapshot = None

        # Replay all logs accumulated before the subscriber connected
        initial_logs = _get_logs(taskId, 0)
        if initial_logs:
            yield {"type": "log", "lines": initial_logs}
            log_offset = len(initial_logs)

        while True:
            snapshot = _status_snapshot_dict(taskId)
            # Don't include the full logs list in SSE status events — too large
            snapshot.pop("logs", None)
            snapshot["type"] = "status"

            # Only yield if status-related fields have changed
            if snapshot != last_snapshot:
                yield snapshot
                last_snapshot = snapshot

            new_lines = _get_logs(taskId, log_offset)
            if new_lines:
                yield {"type": "log", "lines": new_lines}
                log_offset += len(new_lines)

            if snapshot["status"] in terminal:
                # Final flush in case lines arrived after the last poll
                final_lines = _get_logs(taskId, log_offset)
                if final_lines:
                    yield {"type": "log", "lines": final_lines}
                break

            time.sleep(0.5)

    return StreamingResponse(_stream_sse_sync(poller()), media_type="text/event-stream")


@router.post("/app/v0/inference/resolve")
def resolve_inference(
    req: ResolveRequest,
    project_info_getter: ProjectInfoGetter = Depends(deps.project_info_getter),
    root_config: RootConfig = Depends(deps.root_config),
) -> dict:
    """Preview which inference steps would execute for a given request."""
    project: Project = project_info_getter(req.projectKey)
    _validate_model_paths(project, req.models)

    plan = _build_infer_plan(
        project,
        req.models,
        req.sessions,
        video_relative_paths=req.videoRelativePaths or None,
        force=False,
        accepted_licenses=accepted_licenses(root_config),
    )
    model_base = Path(project.paths.model_dir)
    runs = []
    for step in plan.steps:
        try:
            model_rel = str(step.model_dir.relative_to(model_base))
        except ValueError:
            model_rel = str(step.model_dir)
        run: dict = {"model": model_rel, "session": step.session, "kind": step.kind}
        if step.member_of is not None:
            try:
                run["member_of"] = str(step.member_of.relative_to(model_base))
            except ValueError:
                run["member_of"] = str(step.member_of)
        runs.append(run)
    return {
        "runs": runs,
        "skipped_count": plan.skipped_count,
        "blocked": plan.blocked,
        "framesAtATime": automatic_frames_at_a_time(plan),
    }


_accelerator: str | None = None
_accelerator_lock = threading.Lock()


def server_accelerator() -> str:
    """'gpu' or 'cpu' as LP sees this machine, asked in a subprocess so the server does
    not import torch. One caller asks while the others wait for its answer, and the answer
    is kept. A failed check is not kept: it answers 'cpu' (the smaller, safer start) and
    the next caller asks again."""
    global _accelerator
    with _accelerator_lock:
        if _accelerator is not None:
            return _accelerator
        code = "from litpose_app.utils.predict_batch import detect_accelerator; print(detect_accelerator())"
        try:
            out = subprocess.run(
                [sys.executable, "-c", code], capture_output=True, text=True, timeout=300
            ).stdout.strip().splitlines()
            if out and out[-1] in ("gpu", "cpu"):
                _accelerator = out[-1]
                return _accelerator
            logger.warning("Could not detect the accelerator: %r", out[-1:] or "no output")
        except Exception:
            logger.exception("Could not detect the accelerator")
        return "cpu"


def automatic_frames_at_a_time(plan: InferPlan) -> int | None:
    """Prefill for "Frames at a time": the smallest automatic value among the models that
    will predict, so none starts above what worked for it. None when nothing predicts."""
    runs = {
        (s.pretrained_name or s.model_dir, _detector_of(s.predict_args))
        for s in plan.steps
        if s.kind in ("normal", "member")
    }
    if not runs:
        return None
    accelerator = server_accelerator()
    return min(
        predict_batch.automatic_batch_size(
            accelerator, m, det,
            # A pre-trained model not downloaded here yet: the server never fetches its
            # config, but the app knows its backbone kind.
            vit_if_unknown=isinstance(m, str) and bool((s := size_of(m)) and s.vit),
        )
        for m, det in runs
    )


def _detector_of(predict_args: list[str]) -> str | None:
    """The detector dir a crop-and-zoom step passes to litpose predict, if any."""
    if "--detector" in predict_args:
        i = predict_args.index("--detector")
        if i + 1 < len(predict_args):
            return predict_args[i + 1]
    return None
