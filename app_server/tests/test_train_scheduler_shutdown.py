"""Stopping the server stops the training it started, and stale runs get a reason (#217).

These run the real train scheduler process against a temporary LP_SYSTEM_DIR, with a
fake ``litpose`` on PATH that starts a child and sleeps.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import psutil
import pytest
from fastapi.testclient import TestClient

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM is POSIX-only")

# Fake `litpose train`: starts a child, writes both PIDs, then waits. With
# FAKE_SLOW_EXIT set it takes 3 s to exit on SIGINT/SIGTERM, as real training can.
FAKE_LITPOSE = f"""#!{sys.executable}
import os, signal, subprocess, sys, time
if os.environ.get("FAKE_SLOW_EXIT"):
    def _slow(*_):
        time.sleep(3)
        os._exit(1)
    signal.signal(signal.SIGINT, _slow)
    signal.signal(signal.SIGTERM, _slow)
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
open("train_pids.txt", "w").write(f"{{os.getpid()}} {{child.pid}}")
child.wait()
"""

RUNNING = ("STARTING", "STARTED", "PREPARING_CROPS", "TRAINING", "EVALUATING")


def _wait_for(predicate, timeout: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.1)
    return False


def _gone(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


def _kill_leftovers(pids: list[int]) -> None:
    for pid in pids:
        if not _gone(pid):
            psutil.Process(pid).kill()


def _status(model_dir: Path) -> dict:
    return json.loads((model_dir / "train_status.json").read_text())


@pytest.fixture
def scheduler_env(tmp_path, monkeypatch, override_config, register_project):
    """A project with one PENDING model, and env that points a scheduler at it."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "litpose"
    fake.write_text(FAKE_LITPOSE)
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("LP_SYSTEM_DIR", str(override_config.LP_SYSTEM_DIR))
    # A GPU lock of the test's own, not the machine-wide one in /tmp (another LPA on this
    # machine may be training): the scheduler process reads these from the environment.
    from litpose_app.utils import gpu_lock

    lock_path, task_path = str(tmp_path / "gpu.lock"), str(tmp_path / "gpu_task.json")
    monkeypatch.setenv("LITPOSE_GPU_LOCK_PATH", lock_path)
    monkeypatch.setenv("LITPOSE_GPU_TASK_PATH", task_path)
    monkeypatch.setattr(gpu_lock, "GPU_LOCK_PATH", lock_path)
    monkeypatch.setattr(gpu_lock, "GPU_TASK_PATH", task_path)
    src = Path(__file__).resolve().parent.parent / "src"
    monkeypatch.setenv("PYTHONPATH", f"{src}{os.pathsep}{os.environ.get('PYTHONPATH', '')}")

    data_dir = register_project(f"proj-{uuid.uuid4().hex[:8]}")
    model_dir = data_dir / "models" / "m1"
    model_dir.mkdir(parents=True)
    (model_dir / "config.yaml").write_text("model:\n  backbone: resnet50\n")
    return model_dir


def _start_scheduler() -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-m", "litpose_app.train_scheduler"])


def _training_pids(model_dir: Path) -> list[int]:
    pid_file = model_dir / "train_pids.txt"
    assert _wait_for(lambda: pid_file.exists() and pid_file.read_text().strip()), (
        f"training never started: {_status(model_dir)}"
    )
    return [int(p) for p in pid_file.read_text().split()]


@posix_only
def test_sigterm_to_scheduler_stops_training_and_records_why(scheduler_env):
    model_dir = scheduler_env
    (model_dir / "train_status.json").write_text(json.dumps({"status": "PENDING"}))
    scheduler = _start_scheduler()
    pids: list[int] = []
    try:
        pids = _training_pids(model_dir)
        scheduler.send_signal(signal.SIGTERM)
        scheduler.wait(timeout=30)

        assert all(_gone(p) for p in pids), "training still running after the scheduler stopped"
        status = _status(model_dir)
        assert status["status"] == "FAILED"
        assert status["error"]
    finally:
        _kill_leftovers([scheduler.pid, *pids])


@posix_only
def test_ctrl_c_then_server_sigterm_still_records_why(scheduler_env, monkeypatch):
    """Ctrl-C reaches the scheduler and training; the server's shutdown then sends the
    scheduler SIGTERM while it is still waiting for training to exit."""
    monkeypatch.setenv("FAKE_SLOW_EXIT", "1")
    model_dir = scheduler_env
    (model_dir / "train_status.json").write_text(json.dumps({"status": "PENDING"}))
    scheduler = _start_scheduler()
    pids: list[int] = []
    try:
        pids = _training_pids(model_dir)
        os.kill(pids[0], signal.SIGINT)
        scheduler.send_signal(signal.SIGINT)
        time.sleep(0.3)
        scheduler.send_signal(signal.SIGTERM)
        scheduler.wait(timeout=30)

        status = _status(model_dir)
        assert status["status"] == "FAILED"
        assert status["error"]
    finally:
        _kill_leftovers([scheduler.pid, *pids])


def test_run_left_running_is_marked_failed_with_a_reason_on_next_start(scheduler_env):
    model_dir = scheduler_env
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    (model_dir / "train_status.json").write_text(
        json.dumps({"status": "TRAINING", "pid": dead.pid, "progress": {"completed": 7, "total": 300}})
    )
    # Left by a write that was interrupted; it must not block the next one.
    (model_dir / "train_status.tmp").write_text("{")
    scheduler = _start_scheduler()
    try:
        assert _wait_for(lambda: _status(model_dir)["status"] not in RUNNING)
        status = _status(model_dir)
        assert status["status"] == "FAILED"
        assert status["error"]
        # How far it got is kept.
        assert status["pid"] == dead.pid
        assert status["progress"] == {"completed": 7, "total": 300}
    finally:
        scheduler.kill()
        scheduler.wait()


def test_server_shutdown_stops_scheduler_training_and_inference(scheduler_env, tmp_path):
    from litpose_app.main import app
    from litpose_app.routes import inference

    model_dir = scheduler_env
    (model_dir / "train_status.json").write_text(json.dumps({"status": "PENDING"}))

    infer_pid_file = tmp_path / "infer_child.pid"
    infer_cmd = [
        sys.executable,
        "-c",
        "import subprocess, sys\n"
        "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
        f"open({str(infer_pid_file)!r}, 'w').write(str(c.pid))\n"
        "c.wait()\n",
    ]
    task_id = str(uuid.uuid4())
    pids: list[int] = []
    with TestClient(app):
        scheduler_pid = app.state.train_scheduler_process.pid
        pids.append(scheduler_pid)
        inference.set_status(task_id, status=inference.InferenceStatus.RUNNING)
        runner = threading.Thread(
            target=inference._run_subprocess_with_logging, args=(task_id, infer_cmd), daemon=True
        )
        runner.start()
        assert _wait_for(lambda: infer_pid_file.exists() and infer_pid_file.read_text().strip())
        pids.append(int(infer_pid_file.read_text()))
        pids.extend(_training_pids(model_dir))
    try:
        assert all(_gone(p) for p in pids), [p for p in pids if not _gone(p)]
        if sys.platform != "win32":
            # Windows terminate skips the scheduler's cleanup; the next start marks it.
            assert _status(model_dir)["status"] == "FAILED"
    finally:
        _kill_leftovers(pids)


@posix_only
def test_stop_from_jobs_screen_ends_training_frees_the_gpu_and_keeps_it_canceled(
    scheduler_env, client
):
    """Stop on the Jobs screen (#250): the scheduler that runs it lets go of the GPU, and
    its dead-PID check does not turn the stopped run into a failed one."""
    from litpose_app.utils import gpu_lock

    model_dir = scheduler_env
    project_key = model_dir.parent.parent.parent.name  # <tmp>/<key>/data/models/m1
    (model_dir / "train_status.json").write_text(json.dumps({"status": "PENDING"}))
    scheduler = _start_scheduler()
    pids: list[int] = []
    try:
        pids = _training_pids(model_dir)
        job_id = f"train:{project_key}:{model_dir.name}"
        listed = client.post("/app/v0/rpc/listJobs", json={}).json()
        assert listed["gpu"]["taskId"] == job_id and listed["gpu"]["ours"] is True

        assert client.post("/app/v0/rpc/stopJob", json={"id": job_id}).status_code == 200
        assert all(_gone(p) for p in pids), "training still running after Stop"
        assert gpu_lock.GPU_TASK_PATH != "/tmp/litpose_gpu_task.json"
        assert _wait_for(lambda: gpu_lock.read_gpu_task() is None), "GPU still held after Stop"
        # A few scheduler polls later the run is still CANCELED, not FAILED.
        time.sleep(5)
        assert _status(model_dir)["status"] == "CANCELED"
        assert scheduler.poll() is None
    finally:
        scheduler.kill()
        scheduler.wait()
        _kill_leftovers(pids)
