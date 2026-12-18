"""What this server is running, for the Jobs screen (#250).

Each kind of background work registers here when it starts, updates its state and
progress while it runs, and finishes. The registry lives in this server's memory only:
another LPA server on the machine has its own. Training is not registered: its state is
on disk in each model's ``train_status.json``, so ``routes/jobs.py`` reads it there and
every server lists every training run.

Unfinished jobs stay listed until they finish; the last ``FINISHED_KEPT`` finished
jobs stay for the Finished list until the server stops.
"""

from __future__ import annotations

import itertools
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field


class JobKind:
    INFERENCE = "inference"
    TRAINING = "training"
    TRANSCODE = "transcode"
    EXTRACT_FRAMES = "extract_frames"
    DOWNLOAD = "download"
    RECOMMEND = "recommend"


GPU_KINDS = {JobKind.INFERENCE, JobKind.TRAINING}


class JobState:
    PENDING = "PENDING"  # training queued, not started
    WAITING = "WAITING"  # waiting for the GPU
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    STOPPED = "STOPPED"


UNFINISHED = {JobState.PENDING, JobState.WAITING, JobState.RUNNING}

FINISHED_KEPT = 20


@dataclass
class Job:
    """One job: what it is, where it is, and how to stop it (``stop`` is None when it can't)."""

    id: str
    kind: str
    projectKey: str | None = None
    model: str | None = None
    inputs: str | None = None
    state: str = JobState.RUNNING
    # Epoch seconds: when it was asked for, and when it started running (None while waiting).
    queuedAt: float | None = None
    startedAt: float | None = None
    finishedAt: float | None = None
    completed: int | None = None
    total: int | None = None
    unit: str | None = None  # what completed/total count: steps, epochs, frames
    message: str | None = None
    error: str | None = None
    # A pending crop-and-zoom pose model: the detector it waits for.
    waitsOn: str | None = None
    stop: Callable[[], None] | None = field(default=None, repr=False)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "gpu": self.kind in GPU_KINDS,
            "projectKey": self.projectKey,
            "model": self.model,
            "inputs": self.inputs,
            "state": self.state,
            "queuedAt": self.queuedAt,
            "startedAt": self.startedAt,
            "finishedAt": self.finishedAt,
            "completed": self.completed,
            "total": self.total,
            "unit": self.unit,
            "message": self.message,
            "error": self.error,
            "waitsOn": self.waitsOn,
            "canStop": self.stop is not None and self.state in UNFINISHED,
        }


_lock = threading.RLock()
_active: dict[str, Job] = {}
_finished: deque[Job] = deque(maxlen=FINISHED_KEPT)
_ids = itertools.count(1)


def new_id(kind: str) -> str:
    """A job id unique in this server, for kinds that have no id of their own."""
    return f"{kind}:{next(_ids)}"


def register(
    job_id: str,
    kind: str,
    *,
    project_key: str | None = None,
    model: str | None = None,
    inputs: str | None = None,
    state: str = JobState.RUNNING,
    unit: str | None = None,
    stop: Callable[[], None] | None = None,
) -> str:
    """List a job that has started (or is waiting). Returns its id."""
    now = time.time()
    job = Job(
        id=job_id,
        kind=kind,
        projectKey=project_key,
        model=model,
        inputs=inputs,
        state=state,
        queuedAt=now,
        startedAt=now if state == JobState.RUNNING else None,
        unit=unit,
        stop=stop,
    )
    with _lock:
        _active[job_id] = job
    return job_id


def update(job_id: str, **fields) -> None:
    """Change a listed job's fields; a job not listed (or already finished) is ignored.
    A finishing state moves it to the Finished list."""
    with _lock:
        job = _active.get(job_id)
        if job is None:
            return
        for k, v in fields.items():
            setattr(job, k, v)
        if job.state == JobState.RUNNING and job.startedAt is None:
            job.startedAt = time.time()
        if job.state not in UNFINISHED:
            _move_to_finished(job)


def finish(job_id: str, state: str = JobState.COMPLETED, error: str | None = None) -> None:
    """Mark a job finished (completed, failed or stopped)."""
    update(job_id, state=state, error=error)


def record_finished(job: Job) -> None:
    """Add a job that was never registered here to the Finished list (a stopped training run)."""
    with _lock:
        if job.finishedAt is None:
            job.finishedAt = time.time()
        _finished.appendleft(job)


def _move_to_finished(job: Job) -> None:
    _active.pop(job.id, None)
    job.finishedAt = time.time()
    _finished.appendleft(job)


def get(job_id: str) -> Job | None:
    with _lock:
        return _active.get(job_id)


def active() -> list[Job]:
    """Unfinished jobs, oldest first."""
    with _lock:
        return sorted(_active.values(), key=lambda j: j.queuedAt or 0)


def finished() -> list[Job]:
    """Finished jobs, newest first."""
    with _lock:
        return list(_finished)


def reset() -> None:
    """Forget every job (tests)."""
    with _lock:
        _active.clear()
        _finished.clear()
