"""The Jobs screen (#250): list what runs and waits on this machine, and stop it.

Each server lists its own jobs (``litpose_app.jobs``) plus every training run, which it
reads from ``train_status.json`` in each registered project's model directory. When
another server's job holds the GPU, only the GPU task file says so: it shows as "held
by another server", with no progress and no Stop (only that server can release it).
"""

from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path

import portalocker
import psutil
import yaml
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .. import cropzoom, deps, jobs
from ..rootconfig import RootConfig
from ..train_scheduler import _RUNNING, _is_pid_alive, _read_status, _write_status
from ..utils.gpu_lock import read_gpu_task
from ..utils.process_tree import stop_process_tree

logger = logging.getLogger(__name__)
router = APIRouter()

# How long Stop waits for a scheduler that is launching a run in the same project.
SCHEDULER_LOCK_WAIT_S = 10.0

# What a running run is doing, under its "Training" kind; nothing while it simply trains.
_TRAINING_MESSAGE = {
    "STARTING": "Starting",
    "PREPARING_CROPS": "Crop and zoom: preparing crops",
    "EVALUATING": "Evaluating",
}


def training_task_id(project_key: str, model_name: str) -> str:
    """The id the train scheduler puts in the GPU task file, also the job's id."""
    return f"train:{project_key}:{model_name}"


# config.yaml → its label file(s), keyed by (path, mtime_ns): read again only when it changes.
_inputs_cache: dict[Path, tuple[int, str | None]] = {}


def _training_inputs(model_dir: Path) -> str | None:
    """The label file(s) a model trains on, from its config.yaml (cached by mtime)."""
    path = model_dir / "config.yaml"
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        return None
    cached = _inputs_cache.get(path)
    if cached and cached[0] == mtime:
        return cached[1]
    try:
        config = yaml.safe_load(path.read_text()) or {}
        csv = (config.get("data") or {}).get("csv_file")
    except Exception:
        csv = None
    if isinstance(csv, list):
        inputs = ", ".join(Path(str(c)).name for c in csv)
    else:
        inputs = Path(str(csv)).name if csv else None
    _inputs_cache[path] = (mtime, inputs)
    return inputs


def _process_started(pid: int) -> float | None:
    try:
        return psutil.Process(pid).create_time()
    except Exception:
        return None


def _detector_waited_on(base: Path, model_dir: Path) -> str | None:
    """The crop-and-zoom detector a pending model waits for, or None."""
    try:
        cz = cropzoom.read_cropzoom(model_dir)
    except Exception:
        return None
    if cz and cropzoom.detector_problem(base, cz.detector):
        return cz.detector
    return None


def _scan_project(project_key: str, base: Path) -> list[tuple[jobs.Job, Path]]:
    """Pending and running training in one model directory. Reads only each run's
    train_status.json; config.yaml and cropzoom.yaml only for pending and running runs."""
    found: list[tuple[jobs.Job, Path]] = []
    for d in sorted(p for p in base.iterdir() if p.is_dir()):
        ts = _read_status(d / "train_status.json")
        if ts is None:
            continue
        if ts.status == "PENDING":
            detector = _detector_waited_on(base, d)
            job = jobs.Job(
                id=training_task_id(project_key, d.name),
                kind=jobs.JobKind.TRAINING,
                state=jobs.JobState.PENDING,
                message=f"Waiting for detector {detector}" if detector else "Starts when the GPU is free",
                waitsOn=detector,
            )
        elif ts.status in _RUNNING:
            if not ts.pid or not _is_pid_alive(ts.pid):
                continue
            job = jobs.Job(
                id=training_task_id(project_key, d.name),
                kind=jobs.JobKind.TRAINING,
                state=jobs.JobState.RUNNING,
                startedAt=_process_started(ts.pid),
                message=_TRAINING_MESSAGE.get(ts.status),
            )
            if ts.progress:
                job.completed = ts.progress.completed
                job.total = ts.progress.total
        else:
            continue
        job.projectKey = project_key
        job.model = d.name
        job.inputs = _training_inputs(d)
        job.unit = "epochs"
        job.stop = lambda: None  # marks it stoppable; stopJob handles training itself
        found.append((job, d))
    return found


def _scan_training(root_config: RootConfig) -> tuple[list[tuple[jobs.Job, Path]], list[str]]:
    found: list[tuple[jobs.Job, Path]] = []
    errors: list[str] = []
    try:
        all_paths = deps.project_util(root_config=root_config).get_all_project_paths()
    except Exception as e:
        logger.exception("Could not read the project list for the Jobs screen")
        return found, [f"Could not read the project list: {e}"]
    for project_key, paths in all_paths.items():
        base = paths.model_dir if paths else None
        try:
            if not base or not base.is_dir():
                continue
            found += _scan_project(project_key, base)
        except OSError as e:
            # One unreadable folder (a dropped network share) must not hide the rest.
            logger.warning("Jobs screen: could not read %s: %s", base, e)
            errors.append(f"Could not read the models of project {project_key}: {e}")
    return found, errors


# Every open tab asks every 2-5 s: callers within SCAN_KEPT_S of a scan share it.
SCAN_KEPT_S = 1.0
_scan_lock = threading.Lock()
_scan_cache: tuple[float, Path, tuple] | None = None


def training_jobs(
    root_config: RootConfig, fresh: bool = False
) -> tuple[list[tuple[jobs.Job, Path]], list[str]]:
    """Every pending or running training run on this machine, with its model directory,
    and what could not be read.

    A run whose process is gone is left out: the scheduler marks it failed. A scan less
    than SCAN_KEPT_S old is reused unless ``fresh``; callers meanwhile wait for one scan.
    """
    global _scan_cache
    key = root_config.PROJECTS_TOML_PATH
    with _scan_lock:
        now = time.monotonic()
        if (
            not fresh
            and _scan_cache is not None
            and _scan_cache[1] == key
            and now - _scan_cache[0] < SCAN_KEPT_S
        ):
            return _scan_cache[2]
        result = _scan_training(root_config)
        _scan_cache = (time.monotonic(), key, result)
        return result


def reset_scan() -> None:
    """Forget the last scan, so the next listJobs reads the disk again."""
    global _scan_cache
    with _scan_lock:
        _scan_cache = None


def reset_cache() -> None:
    """Forget the last scan and cached configs (tests)."""
    reset_scan()
    _inputs_cache.clear()


def _gpu_holder(training: list[tuple[jobs.Job, Path]]) -> dict | None:
    """Who holds the GPU, from the task file; ``ours`` is False for another server's job.

    Ours: inference whose lock this server process holds, or a training run listed here.
    A holder whose process is gone is left out (that server stopped; the OS freed the lock).
    """
    task = read_gpu_task()
    if not task or not task.get("taskId"):
        return None
    pid = task.get("pid")
    if pid is not None and not _is_pid_alive(pid):
        return None
    task_id = task["taskId"]
    if task_id.startswith("train:"):
        ours = any(j.id == task_id for j, _ in training)
    else:
        # Inference takes the lock in the server process; after Stop the job leaves the
        # list while its thread still holds the lock, so the PID says whose it is.
        ours = pid == os.getpid() if pid is not None else jobs.get(task_id) is not None
    return {
        "taskId": task_id,
        "type": task.get("type"),
        "projectKey": task.get("projectKey"),
        "pid": pid,
        "startedAt": task.get("startedAt"),
        "ours": ours,
    }


@router.post("/app/v0/rpc/listJobs")
def list_jobs(root_config: RootConfig = Depends(deps.root_config)) -> dict:
    """Running and waiting jobs (this server's, plus all training), who holds the GPU,
    and this server's finished jobs, newest first."""
    training, errors = training_jobs(root_config)
    listed = [j.to_dict() for j, _ in training]
    listed += [j.to_dict() for j in jobs.active()]
    return {
        "gpu": _gpu_holder(training),
        "jobs": listed,
        "finished": [j.to_dict() for j in jobs.finished()],
        "errors": errors,
    }


class StopJobRequest(BaseModel):
    id: str


class _Unconfirmed(Exception):
    """The run's PID is alive, but it can't be confirmed to be the run."""


def _training_process(pid: int, model_dir: Path) -> psutil.Process | None:
    """The run's process (it runs in ``model_dir``), or None if PID ``pid`` is gone.

    Raises _Unconfirmed when a live process has that PID but its folder can't be read or
    is another one: it may be a process that got the PID, or a run we may not inspect.
    """
    try:
        proc = psutil.Process(pid)
        if proc.status() == psutil.STATUS_ZOMBIE:
            return None
        cwd = Path(proc.cwd()).resolve()
    except psutil.NoSuchProcess:
        return None
    except (psutil.AccessDenied, OSError) as e:
        raise _Unconfirmed() from e
    if cwd != model_dir.resolve():
        raise _Unconfirmed()
    return proc


def stop_training(model_dir: Path) -> bool:
    """Stop a pending or running training run. Returns False if it was neither.

    Holds the project's scheduler lock, so no scheduler launches the run meanwhile.
    Writes CANCELED before ending the process tree, so the scheduler's dead-PID check
    doesn't record the run as failed, and again after if it still reads as running (LP's
    progress callback may have written over it; a run that completed meanwhile stays
    COMPLETED). The scheduler that runs it sees the process gone and frees the GPU.
    Refuses (409), writing nothing, when the PID is alive but can't be confirmed.
    """
    status_path = model_dir / "train_status.json"
    lock = portalocker.Lock(
        str(model_dir.parent / "scheduler.lock"), mode="a", timeout=SCHEDULER_LOCK_WAIT_S
    )
    try:
        lock.acquire()
    except portalocker.exceptions.LockException:
        raise HTTPException(409, "The training scheduler is busy; try Stop again.")
    try:
        ts = _read_status(status_path)
        if ts is None or (ts.status != "PENDING" and ts.status not in _RUNNING):
            return False
        proc = None
        if ts.status != "PENDING" and ts.pid:
            try:
                proc = _training_process(ts.pid, model_dir)
            except _Unconfirmed:
                raise HTTPException(
                    409,
                    f"Could not confirm that process {ts.pid} is this training run, "
                    "so it was not stopped.",
                )
        stopped = ts.model_copy(update={"status": "CANCELED", "error": None})
        _write_status(status_path, stopped)
        if proc is not None:
            logger.info("Stopping training pid=%s for %s", ts.pid, model_dir)
            stop_process_tree(proc)
            after = _read_status(status_path)
            if after is not None and after.status in _RUNNING:
                _write_status(status_path, after.model_copy(update={"status": "CANCELED", "error": None}))
        return True
    finally:
        lock.release()


@router.post("/app/v0/rpc/stopJob")
def stop_job(
    request: StopJobRequest, root_config: RootConfig = Depends(deps.root_config)
) -> dict:
    """Stop a job listed by listJobs: a training run (from any server), or one of this
    server's jobs that can stop."""
    training, _ = training_jobs(root_config, fresh=True)
    for job, model_dir in training:
        if job.id == request.id:
            if stop_training(model_dir):
                job.state = jobs.JobState.STOPPED
                job.stop = None
                job.finishedAt = time.time()
                jobs.record_finished(job)
                reset_scan()
            return {"ok": True}

    job = jobs.get(request.id)
    if job is None:
        holder = _gpu_holder(training)
        if holder and holder["taskId"] == request.id and not holder["ours"]:
            raise HTTPException(
                409, "Another Lightning Pose App server started this job; stop it there."
            )
        # Finished meanwhile: nothing to stop.
        return {"ok": True}
    if job.stop is None:
        raise HTTPException(409, "This job can't be stopped.")
    job.stop()
    return {"ok": True}
