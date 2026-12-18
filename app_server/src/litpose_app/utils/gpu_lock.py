"""GPU lock management using portalocker to serialise training and inference tasks."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import time
from collections.abc import Generator
from pathlib import Path

import portalocker

# Machine-wide by default. Tests that start a real train scheduler point these elsewhere
# (the scheduler is a separate process, so it reads them from the environment).
GPU_LOCK_PATH = os.environ.get("LITPOSE_GPU_LOCK_PATH", "/tmp/litpose_gpu.lock")
GPU_TASK_PATH = os.environ.get("LITPOSE_GPU_TASK_PATH", "/tmp/litpose_gpu_task.json")

logger = logging.getLogger(__name__)


def _write_gpu_task(task_type: str, task_id: str, project_key: str | None = None) -> None:
    """Atomically write current GPU task metadata to disk.

    ``pid`` (the process holding the lock) and ``startedAt`` (epoch seconds) let another
    server's Jobs screen say who holds the GPU and since when (#250).
    """
    tmp = Path(GPU_TASK_PATH + ".tmp")
    data = {"type": task_type, "taskId": task_id, "pid": os.getpid(), "startedAt": time.time()}
    if project_key:
        data["projectKey"] = project_key
    tmp.write_text(json.dumps(data))
    tmp.rename(GPU_TASK_PATH)


def clear_gpu_task() -> None:
    """Remove the GPU task metadata file, ignoring errors if it doesn't exist."""
    try:
        Path(GPU_TASK_PATH).unlink(missing_ok=True)
    except Exception:
        pass


def read_gpu_task() -> dict | None:
    """Return the current GPU task metadata dict, or None if no task is active."""
    try:
        return json.loads(Path(GPU_TASK_PATH).read_text())
    except Exception:
        return None


def clear_stale_gpu_task() -> bool:
    """Attempts to clear the GPU task state if it's found to be stale.

    A task is considered stale if its metadata file exists but the corresponding
    OS-level GPU lock is not held by any process.

    Returns True if the state was cleared or didn't exist, False if it's currently active.
    """
    if not Path(GPU_TASK_PATH).exists():
        return True

    lock = portalocker.Lock(GPU_LOCK_PATH, mode="a", timeout=0)
    try:
        lock.acquire()
        try:
            # We acquired the lock, so any existing task info must be stale.
            # (No process currently holds the lock).
            clear_gpu_task()
            logger.info("Cleared stale GPU task info (OS lock was free)")
            return True
        finally:
            lock.release()
    except (portalocker.exceptions.LockException, portalocker.exceptions.AlreadyLocked):
        # Lock is currently held; the task is not stale.
        return False
    except Exception:
        # For other errors, don't clear (better to be safe).
        logger.exception("Failed to check for stale GPU task")
        return False


@contextlib.contextmanager
def gpu_lock_blocking(
    task_type: str, task_id: str, project_key: str | None = None
) -> Generator[None, None, None]:
    """Blocking GPU lock. Waits until acquired."""
    # portalocker.Lock by default includes NON_BLOCKING flag in LOCK_METHOD.
    # We explicitly remove it to ensure we use the OS-level blocking lock.
    flags = portalocker.LOCK_EX
    lock = portalocker.Lock(GPU_LOCK_PATH, mode="a", timeout=None, flags=flags)
    try:
        lock.acquire()
    except Exception:
        logger.exception(f"Failed to acquire GPU lock for {task_id}")
        raise
    try:
        _write_gpu_task(task_type, task_id, project_key=project_key)
        yield
    finally:
        clear_gpu_task()
        try:
            lock.release()
        except Exception:
            logger.exception(f"Failed to release GPU lock for {task_id}")


@contextlib.contextmanager
def gpu_lock_nonblocking(
    task_type: str, task_id: str, project_key: str | None = None
) -> Generator[portalocker.Lock, None, None]:
    """Non-blocking GPU lock. Raises portalocker.LockException if busy."""
    lock = portalocker.Lock(GPU_LOCK_PATH, mode="a", timeout=0)
    lock.acquire()  # raises LockException if busy; no cleanup needed since lock wasn't held
    try:
        _write_gpu_task(task_type, task_id, project_key=project_key)
        yield lock
    finally:
        clear_gpu_task()
        lock.release()
