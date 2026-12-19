"""Background process that polls for PENDING training tasks and launches litpose train."""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import portalocker
import psutil

from . import cropzoom, deps
from .routes.models import TrainStatus
from .utils.gpu_lock import clear_gpu_task, gpu_lock_nonblocking, read_gpu_task
from .utils.litpose_cli import litpose_executable
from .utils.process_tree import stop_process_tree

logger = logging.getLogger(__name__)


def _is_pid_alive(pid: int) -> bool:
    """Checks if a process with the given PID is still alive.

    Uses psutil for a cross-platform check. On Unix-like systems, it explicitly
    checks for and attempts to reap zombie processes.
    """
    if pid is None:
        return False

    try:
        process = psutil.Process(pid)

        # On Unix-like systems, explicitly check for and handle zombie processes.
        # psutil.is_running() might return True for zombies in recent versions,
        # so we check status directly.
        if sys.platform != "win32":
            if process.status() == psutil.STATUS_ZOMBIE:
                logger.debug(f"Detected zombie process {pid}")
                try:
                    # Attempt to reap the zombie process.
                    # os.waitpid will clean up the zombie entry from the process table.
                    res_pid, status = os.waitpid(pid, os.WNOHANG)
                    if res_pid == pid:
                        logger.debug(f"Reaped zombie process {pid}")
                except ChildProcessError:
                    # This PID is not a child of the current process, so we can't reap it directly.
                    # It has likely been adopted by init. We still consider it not "alive" for our purpose.
                    pass
                except ProcessLookupError:
                    # PID already gone (e.g., reaped by another process or concurrent call).
                    pass
                except Exception as e:
                    logger.warning(
                        f"Error attempting to reap zombie process {pid}: {e}"
                    )
                return False  # A zombie process is not considered "alive" for active tasks.

        # If not a zombie (or on Windows where zombies don't exist), check if it's running.
        return process.is_running()

    except psutil.NoSuchProcess:
        # The PID does not exist at all, or it has terminated and been fully reaped.
        # On Unix, we can optionally attempt a final reap just in case, though it's less likely needed here.
        if sys.platform != "win32":
            try:
                res_pid, status = os.waitpid(pid, os.WNOHANG)
                if res_pid == pid:
                    logger.debug(f"Reaped terminated process {pid} after NoSuchProcess")
            except (ChildProcessError, ProcessLookupError):
                pass
            except Exception as e:
                logger.warning(f"Error during post-NoSuchProcess reap for {pid}: {e}")
        return False
    except psutil.AccessDenied:
        # Process exists but we don't have sufficient permissions to inspect it.
        # In this scenario, it's safer to assume the process is still active
        # to avoid accidentally launching another training session for it.
        logger.warning(
            f"Access denied when checking PID {pid} with psutil. "
            "Assuming process is alive to prevent double-launch."
        )
        return True
    except Exception as e:
        logger.exception(f"Unexpected error when checking PID {pid} with psutil: {e}")
        return False


def _read_status(path: Path) -> TrainStatus | None:
    """Read and parse a train_status.json file, returning None on any error."""
    try:
        data = path.read_text()
        return TrainStatus.model_validate(json.loads(data))
    except Exception:
        return None


def _write_status(path: Path, status: TrainStatus) -> None:
    """Atomically write a TrainStatus to the given path via a temp file."""
    tmp = path.with_suffix(".tmp")
    # "w", not "x": a .tmp left by an interrupted write must not block every later one.
    with open(tmp, "w") as f:
        json.dump(status.model_dump(), f, indent=2)
    tmp.replace(path)


def _launch_training(model_dir: Path, model_base: Path) -> subprocess.Popen:
    """Spawn a litpose train subprocess for model_dir, updating train_status.json to STARTED.

    A crop-and-zoom pose model runs ``tasks.cropzoom_train`` instead (crops, then train),
    as one process so the GPU lock covers it, with status PREPARING_CROPS.
    """
    config_path = model_dir / "config.yaml"
    status_path = model_dir / "train_status.json"
    stdout_path = model_dir / "train_stdout.log"
    stderr_path = model_dir / "train_stderr.log"

    _write_status(status_path, TrainStatus(status="STARTING"))

    cmd = [litpose_executable(), "train", str(config_path), "--output_dir", str(model_dir)]
    running = "STARTED"
    if (cz := cropzoom.read_cropzoom(model_dir)) is not None:
        det_dir = model_base / cz.detector
        cmd = [sys.executable, "-m", "litpose_app.tasks.cropzoom_train", str(model_dir), str(det_dir)]
        running = "PREPARING_CROPS"

    with open(stdout_path, "ab", buffering=0) as out, open(
        stderr_path, "ab", buffering=0
    ) as err:
        proc = subprocess.Popen(cmd, stdout=out, stderr=err, cwd=str(model_dir))

    _write_status(status_path, TrainStatus(status=running, pid=proc.pid))
    logger.info("Launched training pid=%s for %s", proc.pid, model_dir)
    return proc


def _fail(model_dir: Path, message: str, current: TrainStatus | None = None) -> None:
    """Mark a task FAILED with a message, also written to its stderr log. Given the
    current status, its other fields (pid, how far training got) are kept."""
    failed = (
        current.model_copy(update={"status": "FAILED", "error": message})
        if current
        else TrainStatus(status="FAILED", error=message)
    )
    _write_status(model_dir / "train_status.json", failed)
    with open(model_dir / "train_stderr.log", "a") as err:
        err.write(f"[LPA] {message}\n")


def _next_launchable(base: Path) -> Path | None:
    """The first PENDING model that can start now.

    A crop-and-zoom pose model stays PENDING while its detector trains, and fails with a
    message when the detector failed or is gone.
    """
    for d in sorted(p for p in base.iterdir() if p.is_dir()):
        ts = _read_status(d / "train_status.json")
        if not ts or ts.status != "PENDING":
            continue
        try:
            cz = cropzoom.read_cropzoom(d)
        except Exception as e:
            _fail(d, f"{cropzoom.CROPZOOM_FILE} could not be read: {e}")
            continue
        problem = cz and cropzoom.detector_problem(base, cz.detector)
        if not problem:
            return d
        if cropzoom.read_status(base / cz.detector) not in _WAIT_FOR:
            _fail(d, problem)
    return None


# Statuses of a run whose training process should be alive.
_RUNNING = ("STARTING", "STARTED", "PREPARING_CROPS", "TRAINING", "EVALUATING")

STOPPED_AT_SHUTDOWN = "Training was stopped because Lightning Pose App shut down."


def _defunct_message(pid: int) -> str:
    return (
        f"Training was interrupted: its process (PID {pid}) is no longer running. "
        "The app or the computer may have stopped while it trained."
    )


def _stop_active_training(proc: subprocess.Popen | None, model_dir: Path | None) -> None:
    """At scheduler exit: stop the training it started and record why, so the status
    is right while the app is stopped (#217). A run that already finished is left alone."""
    if proc is None or model_dir is None:
        return
    if _is_pid_alive(proc.pid):
        logger.info("Stopping training pid=%s for %s", proc.pid, model_dir)
        stop_process_tree(proc.pid)
    ts = _read_status(model_dir / "train_status.json")
    if ts and ts.status in _RUNNING:
        _fail(model_dir, STOPPED_AT_SHUTDOWN, ts)
    clear_gpu_task()


# Detector statuses a crop-and-zoom pose model waits through.
_WAIT_FOR = ("PENDING", "STARTING", "STARTED", "PREPARING_CROPS", "TRAINING", "EVALUATING", "PAUSED")


def train_scheduler_loop(poll_interval_seconds: float = 2.0) -> None:
    """Periodically checks for PENDING tasks and launches at most one training.

    Holds the GPU lock for the entire lifetime of the training subprocess so that
    inference tasks wait rather than running concurrently.
    """
    # GPU lock held across iterations while a training subprocess is alive.
    _gpu_lock_ctx = None
    _active_proc: subprocess.Popen | None = None
    _active_model_dir: Path | None = None

    try:
        while True:
            scheduler_lock_file = None
            try:
                # --- Check if our currently tracked subprocess has finished ---
                if _active_proc is not None:
                    if not _is_pid_alive(_active_proc.pid):
                        logger.info(
                            "Training subprocess pid=%s finished for %s",
                            _active_proc.pid,
                            _active_model_dir,
                        )
                        if _gpu_lock_ctx is not None:
                            try:
                                _gpu_lock_ctx.__exit__(None, None, None)
                            except Exception as e:
                                logger.error("Error releasing GPU lock: %s", e)
                            _gpu_lock_ctx = None
                        _active_proc = None
                        _active_model_dir = None
                    else:
                        # Training still running — GPU is in use, nothing to launch.
                        time.sleep(poll_interval_seconds)
                        continue

                project_util = deps.project_util(root_config=deps.root_config())
                pps = project_util.get_all_project_paths()
                for project_key, project_info in pps.items():
                    if not (
                        project_info
                        and project_info.model_dir
                        and project_info.model_dir.exists()
                    ):
                        continue

                    base = project_info.model_dir
                    lock_path = base / "scheduler.lock"

                    try:
                        scheduler_lock_file = portalocker.Lock(
                            str(lock_path), mode="a", timeout=0
                        )
                        scheduler_lock_file.acquire()
                        logger.debug(f"Acquired scheduler lock on {lock_path}")
                    except portalocker.exceptions.LockException:
                        logger.debug(
                            f"Another scheduler holds the lock on {lock_path}. Skipping."
                        )
                        continue

                    # Mark any tasks whose process died as FAILED
                    for d in [p for p in base.iterdir() if p.is_dir()]:
                        status_path = d / "train_status.json"
                        ts = _read_status(status_path)
                        if (
                            ts
                            and ts.status in _RUNNING
                            and ts.pid
                            and not _is_pid_alive(ts.pid)
                        ):
                            _fail(d, _defunct_message(ts.pid), ts)
                            logger.info("Marked %s as FAILED due to defunct PID %s", d.name, ts.pid)
                            # Also clear the GPU task if it matches this defunct task.
                            # This prevents the UI from showing a stuck active task after it failed.
                            defunct_task_id = f"train:{project_key}:{d.name}"
                            current_gpu_task = read_gpu_task()
                            if current_gpu_task and current_gpu_task.get("taskId") == defunct_task_id:
                                clear_gpu_task()
                                logger.info("Cleared stale GPU task info for defunct task %s", defunct_task_id)

                    next_dir = _next_launchable(base)
                    if next_dir is None:
                        continue

                    # Try to acquire the GPU lock (non-blocking — inference may be running)
                    task_id = f"train:{project_key}:{next_dir.relative_to(base)}"
                    try:
                        ctx = gpu_lock_nonblocking("training", task_id, project_key=project_key)
                        ctx.__enter__()
                    except portalocker.exceptions.LockException:
                        logger.debug("GPU busy (inference running), will retry.")
                        continue

                    proc = _launch_training(next_dir, base)
                    _gpu_lock_ctx = ctx
                    _active_proc = proc
                    _active_model_dir = next_dir
                    logger.info("Launched training for %s", next_dir.name)
                    break  # Only launch one task per cycle

            except Exception:
                logger.exception("Error in train scheduler loop")
            finally:
                if scheduler_lock_file:
                    try:
                        scheduler_lock_file.release()
                        logger.debug("Released scheduler lock.")
                    except Exception as e:
                        logger.error("Error releasing scheduler lock: %s", e)
                time.sleep(poll_interval_seconds)

    finally:
        # Runs on SIGTERM/SIGHUP (SystemExit) and Ctrl-C (KeyboardInterrupt). A second
        # signal (the server's SIGTERM right after Ctrl-C) must not cut this short.
        _ignore_stop_signals()
        _stop_active_training(_active_proc, _active_model_dir)
        if _gpu_lock_ctx is not None:
            try:
                _gpu_lock_ctx.__exit__(None, None, None)
            except Exception as e:
                logger.error("Error releasing GPU lock: %s", e)

_STOP_SIGNALS = ("SIGTERM", "SIGHUP", "SIGINT")


def _ignore_stop_signals() -> None:
    """Ignore further stop signals while the scheduler cleans up (main thread only)."""
    if threading.current_thread() is not threading.main_thread():
        return
    for name in _STOP_SIGNALS:
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), signal.SIG_IGN)


def _exit_on_stop_signals() -> None:
    """Turn SIGTERM (server shutdown) and SIGHUP (terminal closed) into SystemExit, so
    train_scheduler_loop stops its training on the way out. Windows has neither signal:
    there the server stops the scheduler's process tree and the next start marks the run."""
    def _exit(signum: int, _frame: object) -> None:
        _ignore_stop_signals()
        raise SystemExit(128 + signum)

    for name in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _exit)


def _train_scheduler_process_target() -> None:
    """Wrapper function to run train_scheduler_loop in a separate process."""
    # Configure logging for the child process.
    # This ensures logs from the child process are properly handled,
    # even if the main application's logging configuration changes.
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s"
    )
    child_logger = logging.getLogger(__name__)  # Use the same logger name

    child_logger.info("Train scheduler subprocess online.")
    _exit_on_stop_signals()
    try:
        train_scheduler_loop()
    except SystemExit:
        child_logger.info("Train scheduler subprocess was asked to stop, shutting down.")
    except KeyboardInterrupt:
        # This can happen if the parent sends a SIGINT
        child_logger.info(
            "Train scheduler subprocess received KeyboardInterrupt, shutting down."
        )
    except Exception:
        child_logger.exception(
            "Train scheduler subprocess encountered an unhandled exception and is exiting."
        )
    finally:
        child_logger.info("Train scheduler subprocess exited.")


if __name__ == "__main__":
    _train_scheduler_process_target()
