"""Background process that polls for PENDING training tasks and launches litpose train."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path

import portalocker
import psutil
import yaml

from . import cropzoom, deps
from .routes.models import TrainStatus
from .utils.gpu_lock import clear_gpu_task, gpu_lock_nonblocking, read_gpu_task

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
    # One temp file per process: the crop-and-zoom chain writes the same status file.
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(tmp, "w") as f:
        json.dump(status.model_dump(), f, indent=2)
    tmp.replace(path)


def _fail(model_dir: Path, message: str) -> None:
    """Mark a task FAILED with a message, also written to its stderr log for the Models page."""
    _write_status(model_dir / "train_status.json", TrainStatus(status="FAILED", error=message))
    with open(model_dir / "train_stderr.log", "a") as err:
        err.write(f"[LPA] {message}\n")
    logger.info("Marked %s as FAILED: %s", model_dir.name, message)


def _launch_training(model_dir: Path, model_base: Path) -> subprocess.Popen | None:
    """Spawn training for model_dir, updating train_status.json. Returns None if it failed to start.

    A crop-and-zoom pose model runs ``tasks.cropzoom_train`` (crops from the detector,
    then ``litpose train --detector_model``) as one process, so the GPU lock covers it all.
    A detector on a keypoint subset gets its label file rewritten first.
    """
    config_path = model_dir / "config.yaml"
    status_path = model_dir / "train_status.json"
    stdout_path = model_dir / "train_stdout.log"
    stderr_path = model_dir / "train_stderr.log"

    _write_status(status_path, TrainStatus(status="STARTING"))

    cz = cropzoom.read_cropzoom(model_dir)
    if cz is not None:
        cmd = [
            sys.executable, "-m", "litpose_app.tasks.cropzoom_train",
            str(model_dir), str(cropzoom.detector_dir(model_base, cz)),
        ]
        running_status = "PREPARING_CROPS"
    else:
        try:
            _refresh_detector_labels(model_dir)
        except Exception as e:
            _fail(model_dir, f"Could not write the detector's label file: {e}")
            return None
        cmd = ["litpose", "train", str(config_path), "--output_dir", str(model_dir)]
        running_status = "STARTED"

    with open(stdout_path, "ab", buffering=0) as out, open(
        stderr_path, "ab", buffering=0
    ) as err:
        proc = subprocess.Popen(cmd, stdout=out, stderr=err, cwd=str(model_dir))

    # The crop-and-zoom chain writes its own status as it goes; only fill in its pid if it hasn't yet.
    current = _read_status(status_path)
    if running_status == "STARTED" or (current and current.status == "STARTING"):
        _write_status(status_path, TrainStatus(status=running_status, pid=proc.pid))
    logger.info("Launched training pid=%s for %s", proc.pid, model_dir)
    return proc


def _refresh_detector_labels(model_dir: Path) -> None:
    """For a detector on a keypoint subset, rewrite its label file from the project label file."""
    det = cropzoom.read_detector(model_dir)
    if det is None:
        return
    config = yaml.safe_load((model_dir / "config.yaml").read_text()) or {}
    source = Path(det.label_file)
    if not source.is_absolute():
        source = Path((config.get("data") or {}).get("data_dir") or ".") / source
    cropzoom.write_detector_labels(source, det.keypoints, model_dir / cropzoom.DETECTOR_LABELS)


_RUNNING = ("STARTING", "STARTED", "PREPARING_CROPS", "TRAINING", "EVALUATING")


def _mark_defunct_failed(base: Path, project_key: str) -> None:
    """Mark tasks whose process died as FAILED, and clear their GPU task if it is still shown."""
    for d in [p for p in base.iterdir() if p.is_dir()]:
        status_path = d / "train_status.json"
        ts = _read_status(status_path)
        if ts and ts.status in _RUNNING and ts.pid and not _is_pid_alive(ts.pid):
            _write_status(status_path, TrainStatus(status="FAILED", pid=ts.pid, error=ts.error))
            logger.info("Marked %s as FAILED due to defunct PID %s", d.name, ts.pid)
            # Also clear the GPU task if it matches this defunct task.
            # This prevents the UI from showing a stuck active task after it failed.
            defunct_task_id = f"train:{project_key}:{d.name}"
            current_gpu_task = read_gpu_task()
            if current_gpu_task and current_gpu_task.get("taskId") == defunct_task_id:
                clear_gpu_task()
                logger.info("Cleared stale GPU task info for defunct task %s", defunct_task_id)


def _next_launchable(base: Path) -> Path | None:
    """The first PENDING model that can start now.

    A crop-and-zoom pose model waits (stays PENDING) while its detector trains, and
    fails with a message when the detector failed or is gone; other models go ahead.
    """
    for d in sorted(p for p in base.iterdir() if p.is_dir()):
        ts = _read_status(d / "train_status.json")
        if not ts or ts.status != "PENDING":
            continue
        try:
            cz = cropzoom.read_cropzoom(d)
        except Exception as e:
            _fail(d, f"cropzoom.yaml could not be read: {e}")
            continue
        if cz is None:
            return d
        det_dir = cropzoom.detector_dir(base, cz)
        det_status = cropzoom.detector_status(det_dir)
        if det_status == "COMPLETED" and (det_dir / "config.yaml").is_file():
            return d
        if det_status in ("FAILED", "CANCELED", cropzoom.UNTRAINED) or not (det_dir / "config.yaml").is_file():
            _fail(d, cropzoom.detector_problem(base, cz) or f"Detector model '{cz.detector}' can't be used.")
        # Otherwise the detector is still pending or training: wait.
    return None


def train_scheduler_loop(poll_interval_seconds: float = 2.0) -> None:
    """Periodically checks for PENDING tasks and launches at most one training.

    Holds the GPU lock for the entire lifetime of the training subprocess so that
    inference tasks wait rather than running concurrently.
    """
    # GPU lock held across iterations while a training subprocess is alive.
    _gpu_lock_ctx = None
    _active_proc: subprocess.Popen | None = None
    _active_model_dir: Path | None = None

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

                _mark_defunct_failed(base, project_key)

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
                if proc is None:
                    ctx.__exit__(None, None, None)
                    continue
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
    try:
        train_scheduler_loop()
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
