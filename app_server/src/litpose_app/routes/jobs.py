"""The Jobs screen (#250): list what runs and waits on this machine, and stop it.

Each server lists its own jobs (``litpose_app.jobs``) plus every training run, which it
reads from ``train_status.json`` in each registered project's model directory. When
another server's job holds the GPU, only the GPU task file says so: it shows as "held
by another server", with no progress and no Stop (only that server can release it).
"""

from __future__ import annotations

import logging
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

_TRAINING_MESSAGE = {
    "STARTING": "Starting",
    "STARTED": "Training",
    "PREPARING_CROPS": "Crop and zoom: preparing crops",
    "TRAINING": "Training",
    "EVALUATING": "Evaluating",
}


def training_task_id(project_key: str, model_name: str) -> str:
    """The id the train scheduler puts in the GPU task file, also the job's id."""
    return f"train:{project_key}:{model_name}"


def _training_inputs(model_dir: Path) -> str | None:
    """The label file(s) a model trains on, from its config.yaml."""
    try:
        config = yaml.safe_load((model_dir / "config.yaml").read_text()) or {}
        csv = (config.get("data") or {}).get("csv_file")
    except Exception:
        return None
    if isinstance(csv, list):
        return ", ".join(Path(str(c)).name for c in csv)
    return Path(str(csv)).name if csv else None


def _process_started(pid: int) -> float | None:
    try:
        return psutil.Process(pid).create_time()
    except Exception:
        return None


def _pending_message(base: Path, model_dir: Path) -> str:
    try:
        cz = cropzoom.read_cropzoom(model_dir)
    except Exception:
        cz = None
    if cz and cropzoom.detector_problem(base, cz.detector):
        return f"Waiting for detector {cz.detector}"
    return "Starts when the GPU is free"


def training_jobs(root_config: RootConfig) -> list[tuple[jobs.Job, Path]]:
    """Every pending or running training run on this machine, with its model directory.

    A run whose process is gone is left out: the scheduler marks it failed.
    """
    found: list[tuple[jobs.Job, Path]] = []
    try:
        all_paths = deps.project_util(root_config=root_config).get_all_project_paths()
    except Exception:
        logger.exception("Could not read the project list for the Jobs screen")
        return found
    for project_key, paths in all_paths.items():
        base = paths.model_dir if paths else None
        if not base or not base.is_dir():
            continue
        for d in sorted(p for p in base.iterdir() if p.is_dir()):
            ts = _read_status(d / "train_status.json")
            if ts is None:
                continue
            job = jobs.Job(
                id=training_task_id(project_key, d.name),
                kind=jobs.JobKind.TRAINING,
                projectKey=project_key,
                model=d.name,
                inputs=_training_inputs(d),
                unit="epochs",
                stop=lambda: None,  # marks it stoppable; stopJob handles training itself
            )
            if ts.status == "PENDING":
                job.state = jobs.JobState.PENDING
                job.message = _pending_message(base, d)
            elif ts.status in _RUNNING:
                if not ts.pid or not _is_pid_alive(ts.pid):
                    continue
                job.state = jobs.JobState.RUNNING
                job.startedAt = _process_started(ts.pid)
                job.message = _TRAINING_MESSAGE.get(ts.status)
                if ts.progress:
                    job.completed = ts.progress.completed
                    job.total = ts.progress.total
            else:
                continue
            found.append((job, d))
    return found


def _gpu_holder() -> dict | None:
    """Who holds the GPU, from the task file; ``ours`` is False for another server's job.

    A holder whose process is gone is left out (that server stopped; the OS freed the lock).
    """
    task = read_gpu_task()
    if not task or not task.get("taskId"):
        return None
    pid = task.get("pid")
    if pid is not None and not _is_pid_alive(pid):
        return None
    task_id = task["taskId"]
    ours = task_id.startswith("train:") or jobs.get(task_id) is not None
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
    listed = [j.to_dict() for j, _ in training_jobs(root_config)]
    listed += [j.to_dict() for j in jobs.active()]
    return {
        "gpu": _gpu_holder(),
        "jobs": listed,
        "finished": [j.to_dict() for j in jobs.finished()],
    }


class StopJobRequest(BaseModel):
    id: str


def _training_process(pid: int, model_dir: Path) -> psutil.Process | None:
    """The run's process, if PID ``pid`` still is it (it runs in ``model_dir``)."""
    try:
        proc = psutil.Process(pid)
        if Path(proc.cwd()).resolve() != model_dir.resolve():
            return None
        return proc
    except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
        return None


def stop_training(model_dir: Path) -> bool:
    """Stop a pending or running training run. Returns False if it was neither.

    Holds the project's scheduler lock, so no scheduler launches the run meanwhile.
    Writes CANCELED before ending the process tree, so the scheduler's dead-PID check
    doesn't record the run as failed, and again after, in case LP's progress callback
    wrote over it. The scheduler that runs it sees the process gone and frees the GPU.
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
        stopped = ts.model_copy(update={"status": "CANCELED", "error": None})
        _write_status(status_path, stopped)
        if ts.status != "PENDING" and ts.pid:
            proc = _training_process(ts.pid, model_dir)
            if proc is not None:
                logger.info("Stopping training pid=%s for %s", ts.pid, model_dir)
                stop_process_tree(proc)
            _write_status(status_path, stopped)
        return True
    finally:
        lock.release()


@router.post("/app/v0/rpc/stopJob")
def stop_job(
    request: StopJobRequest, root_config: RootConfig = Depends(deps.root_config)
) -> dict:
    """Stop a job listed by listJobs: a training run (from any server), or one of this
    server's jobs that can stop."""
    for job, model_dir in training_jobs(root_config):
        if job.id == request.id:
            if stop_training(model_dir):
                job.state = jobs.JobState.STOPPED
                job.stop = None
                job.finishedAt = time.time()
                jobs.record_finished(job)
            return {"ok": True}

    job = jobs.get(request.id)
    if job is None:
        holder = _gpu_holder()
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
