"""Cancelling an inference task stops the wrapper and the litpose predict it started (#223)."""

from __future__ import annotations

import sys
import threading
import time
import uuid
from pathlib import Path

import psutil

from litpose_app.routes import inference

# Stands in for predict_wrapper.py: starts a long-running child (litpose predict),
# writes the child's PID, then waits on it.
WRAPPER_STANDIN = """
import subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
open(sys.argv[1], "w").write(str(child.pid))
child.wait()
"""


def _wait_for(predicate, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def _gone(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


def test_cancel_stops_the_predict_child(client, tmp_path: Path):
    task_id = str(uuid.uuid4())
    pid_file = tmp_path / "child.pid"
    cmd = [sys.executable, "-c", WRAPPER_STANDIN, str(pid_file)]
    inference.set_status(task_id, status=inference.InferenceStatus.RUNNING)

    runner = threading.Thread(
        target=inference._run_subprocess_with_logging, args=(task_id, cmd), daemon=True
    )
    runner.start()
    assert _wait_for(lambda: pid_file.exists() and pid_file.read_text().strip())
    child_pid = int(pid_file.read_text())

    try:
        res = client.post(f"/app/v0/inference/task/{task_id}/cancel")
        assert res.status_code == 200

        assert _wait_for(lambda: _gone(child_pid)), "litpose predict is still running after cancel"
        runner.join(timeout=10)
        assert not runner.is_alive()
        status = client.get(f"/app/v0/inference/task/{task_id}").json()
        assert status["status"] == "CANCELLED"
    finally:
        if not _gone(child_pid):
            psutil.Process(child_pid).kill()
