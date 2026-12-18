"""The Jobs screen (#250): listJobs lists this server's jobs plus every training run,
says who holds the GPU, and stopJob stops training (from any server) and this server's
inference and transcodes."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import portalocker
import psutil
import pytest

from litpose_app import jobs
from litpose_app.routes import inference
from litpose_app.utils import gpu_lock

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="GPU lock is POSIX-only (#221)")

# Stands in for a training process: starts a child (LP's train), writes both PIDs, waits.
TRAINING_STANDIN = """
import os, subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
open("train_pids.txt", "w").write(f"{os.getpid()} {child.pid}")
child.wait()
"""


def _wait_for(predicate, timeout: float = 15.0) -> bool:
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


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """A fresh job registry and a GPU lock and task file of the test's own."""
    jobs.reset()
    monkeypatch.setattr(gpu_lock, "GPU_LOCK_PATH", str(tmp_path / "gpu.lock"))
    monkeypatch.setattr(gpu_lock, "GPU_TASK_PATH", str(tmp_path / "gpu_task.json"))
    yield
    jobs.reset()


@pytest.fixture
def models(register_project) -> Path:
    data_dir = register_project("mice")
    base = data_dir / "models"
    base.mkdir()
    return base


def _model(base: Path, name: str, status: dict) -> Path:
    d = base / name
    d.mkdir()
    (d / "config.yaml").write_text("data:\n  csv_file: CollectedData.csv\n")
    (d / "train_status.json").write_text(json.dumps(status))
    return d


def _status(model_dir: Path) -> dict:
    return json.loads((model_dir / "train_status.json").read_text())


def _list(client) -> dict:
    resp = client.post("/app/v0/rpc/listJobs", json={})
    assert resp.status_code == 200
    return resp.json()


def _start_training_standin(model_dir: Path) -> tuple[subprocess.Popen, list[int]]:
    proc = subprocess.Popen([sys.executable, "-c", TRAINING_STANDIN], cwd=str(model_dir))
    pid_file = model_dir / "train_pids.txt"
    assert _wait_for(lambda: pid_file.exists() and pid_file.read_text().strip())
    return proc, [int(p) for p in pid_file.read_text().split()]


def test_nothing_running_lists_nothing(client, models):
    _model(models, "done", {"status": "COMPLETED"})
    assert _list(client) == {"gpu": None, "jobs": [], "finished": []}


def test_pending_and_running_training_are_listed_and_a_dead_run_is_not(client, models):
    _model(models, "queued", {"status": "PENDING"})
    running = _model(models, "running", {"status": "PENDING"})
    proc, pids = _start_training_standin(running)
    try:
        (running / "train_status.json").write_text(
            json.dumps({"status": "TRAINING", "pid": proc.pid, "progress": {"completed": 3, "total": 300}})
        )
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        _model(models, "died", {"status": "TRAINING", "pid": dead.pid})

        listed = {j["id"]: j for j in _list(client)["jobs"]}
        assert set(listed) == {"train:mice:queued", "train:mice:running"}
        queued = listed["train:mice:queued"]
        assert (queued["state"], queued["kind"], queued["gpu"], queued["canStop"]) == (
            "PENDING", "training", True, True,
        )
        assert queued["inputs"] == "CollectedData.csv"
        run = listed["train:mice:running"]
        assert (run["state"], run["completed"], run["total"], run["unit"]) == ("RUNNING", 3, 300, "epochs")
        assert run["startedAt"] is not None
    finally:
        for pid in pids:
            if not _gone(pid):
                psutil.Process(pid).kill()


def test_stop_running_training_ends_its_process_tree_and_marks_it_canceled(client, models):
    model_dir = _model(models, "m1", {"status": "PENDING"})
    proc, pids = _start_training_standin(model_dir)
    try:
        (model_dir / "train_status.json").write_text(
            json.dumps({"status": "TRAINING", "pid": proc.pid, "progress": {"completed": 1, "total": 10}})
        )
        resp = client.post("/app/v0/rpc/stopJob", json={"id": "train:mice:m1"})
        assert resp.status_code == 200
        assert _wait_for(lambda: all(_gone(p) for p in pids)), "training is still running"
        status = _status(model_dir)
        assert status["status"] == "CANCELED"
        assert status["progress"] == {"completed": 1, "total": 10}

        listed = _list(client)
        assert listed["jobs"] == []
        assert [(j["id"], j["state"]) for j in listed["finished"]] == [("train:mice:m1", "STOPPED")]
    finally:
        for pid in pids:
            if not _gone(pid):
                psutil.Process(pid).kill()


def test_stop_pending_training_cancels_it_before_it_starts(client, models):
    model_dir = _model(models, "m1", {"status": "PENDING"})
    assert client.post("/app/v0/rpc/stopJob", json={"id": "train:mice:m1"}).status_code == 200
    assert _status(model_dir)["status"] == "CANCELED"
    assert _list(client)["jobs"] == []


def test_stop_leaves_alone_a_process_that_reused_the_runs_pid(client, models, tmp_path):
    model_dir = _model(models, "m1", {"status": "PENDING"})
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], cwd=str(elsewhere))
    try:
        (model_dir / "train_status.json").write_text(json.dumps({"status": "TRAINING", "pid": other.pid}))
        assert client.post("/app/v0/rpc/stopJob", json={"id": "train:mice:m1"}).status_code == 200
        assert other.poll() is None, "a process outside the model folder was stopped"
        assert _status(model_dir)["status"] == "CANCELED"
    finally:
        other.kill()
        other.wait()


def test_another_servers_gpu_job_shows_as_held_elsewhere_and_cannot_be_stopped(client, models):
    holder = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        Path(gpu_lock.GPU_TASK_PATH).write_text(json.dumps({
            "type": "inference", "taskId": "abc", "projectKey": "mighty-mouse-tiny",
            "pid": holder.pid, "startedAt": 1.0,
        }))
        gpu = _list(client)["gpu"]
        assert gpu["ours"] is False
        assert (gpu["taskId"], gpu["projectKey"], gpu["pid"]) == ("abc", "mighty-mouse-tiny", holder.pid)

        resp = client.post("/app/v0/rpc/stopJob", json={"id": "abc"})
        assert resp.status_code == 409
    finally:
        holder.kill()
        holder.wait()
    # Its server is gone: the OS freed the lock, so nothing holds the GPU.
    assert _list(client)["gpu"] is None


def test_gpu_task_file_names_its_process_and_start(tmp_path):
    with gpu_lock.gpu_lock_nonblocking("training", "train:p:m", project_key="p"):
        task = gpu_lock.read_gpu_task()
    assert task["pid"] == os.getpid()
    assert abs(task["startedAt"] - time.time()) < 60


@posix_only
def test_inference_waits_then_stop_from_jobs_screen_cancels_it(client, models):
    """A waiting inference job is listed as WAITING behind the GPU holder; Stop ends it."""
    task_id = str(uuid.uuid4())
    holder = portalocker.Lock(gpu_lock.GPU_LOCK_PATH, mode="a", timeout=0)
    holder.acquire()
    try:
        plan = inference.InferPlan(steps=[], skipped_count=0)
        inference._start_batch_inference_background(task_id, plan, "mice")
        listed = {j["id"]: j for j in _list(client)["jobs"]}
        assert listed[task_id]["state"] == "WAITING"
        assert listed[task_id]["kind"] == "inference"
        assert listed[task_id]["projectKey"] == "mice"
        assert listed[task_id]["canStop"] is True

        assert client.post("/app/v0/rpc/stopJob", json={"id": task_id}).status_code == 200
        assert inference.get_or_create_status(task_id).status == inference.InferenceStatus.CANCELLED
        listed = _list(client)
        assert task_id not in {j["id"] for j in listed["jobs"]}
        assert [(j["id"], j["state"]) for j in listed["finished"]] == [(task_id, "STOPPED")]
    finally:
        holder.release()
    # The stopped task takes the lock, sees the stop and lets go at once.
    assert _wait_for(lambda: inference._futures_by_task[task_id].done())


@posix_only
def test_inference_progress_and_completion_show_on_the_jobs_screen(client, models):
    task_id = str(uuid.uuid4())
    plan = inference.InferPlan(steps=[], skipped_count=0)
    inference._start_batch_inference_background(task_id, plan, "mice").result(timeout=10)
    finished = _list(client)["finished"]
    assert [(j["id"], j["state"]) for j in finished] == [(task_id, "COMPLETED")]


def test_stopping_a_transcode_ends_ffmpeg_and_removes_its_output(
    client, register_project, monkeypatch
):
    from litpose_app.routes import videos as videos_mod

    data_dir = register_project("demo")
    src = data_dir / "videos" / "run_camA.mp4"
    src.parent.mkdir(parents=True)
    src.write_bytes(b"original")
    monkeypatch.setattr(videos_mod, "_ffprobe_total_frames", lambda p: 100)

    terminated = threading.Event()

    class SlowFfmpeg:
        """Writes some output and a progress line, then runs until terminated."""

        def __init__(self, cmd, stdout=None, stderr=None, text=None):
            Path(cmd[-1]).write_bytes(b"partial")
            self.returncode = None
            self.stderr = self._lines()

        def _lines(self):
            yield "frame=   7\n"
            terminated.wait(10)

        def terminate(self):
            terminated.set()
            self.returncode = -15

        def wait(self):
            return self.returncode

    import subprocess as _subprocess

    monkeypatch.setattr(_subprocess, "Popen", SlowFfmpeg)
    tmp = videos_mod._in_place_temp_path(src)
    fut = videos_mod._start_transcode_background(
        src.name, src, tmp, status_key=str(src), project_key="demo", item="videos/run_camA.mp4"
    )
    assert _wait_for(lambda: any(j["completed"] == 7 for j in _list(client)["jobs"]))
    (job,) = _list(client)["jobs"]
    assert (job["kind"], job["projectKey"], job["inputs"], job["total"], job["canStop"]) == (
        "transcode", "demo", "videos/run_camA.mp4", 100, True,
    )

    assert client.post("/app/v0/rpc/stopJob", json={"id": job["id"]}).status_code == 200
    fut.result(timeout=10)
    assert not tmp.exists()
    assert src.read_bytes() == b"original"
    assert videos_mod.get_or_create_status(str(src)).transcodeStatus == "ERROR"
    assert [j["state"] for j in _list(client)["finished"]] == ["STOPPED"]


def test_a_job_that_cannot_stop_refuses(client):
    job_id = jobs.register("extract_frames:1", jobs.JobKind.EXTRACT_FRAMES, project_key="mice")
    (listed,) = _list(client)["jobs"]
    assert listed["canStop"] is False
    assert client.post("/app/v0/rpc/stopJob", json={"id": job_id}).status_code == 409


def test_finished_list_keeps_the_newest_twenty():
    for i in range(25):
        jobs.register(f"j{i}", jobs.JobKind.RECOMMEND)
        jobs.finish(f"j{i}")
    finished = jobs.finished()
    assert len(finished) == jobs.FINISHED_KEPT
    assert finished[0].id == "j24"


def test_frame_extraction_is_listed_while_it_runs(client, register_project, monkeypatch):
    from litpose_app.routes import extract_frames as route

    data_dir = register_project("demo", views=[], keypoints=["nose"])
    seen: list[dict] = []
    monkeypatch.setattr(route, "extract_frames_task", lambda *a, **k: seen.extend(_list(client)["jobs"]))
    resp = client.post(
        "/app/v0/rpc/extractFrames",
        json={
            "projectKey": "demo",
            "session": {"views": [{"viewName": "", "videoPath": str(data_dir / "videos" / "s1.mp4")}]},
            "method": "random",
            "options": {"nFrames": 20},
        },
    )
    assert resp.status_code == 200, resp.text
    assert [(j["kind"], j["state"], j["inputs"]) for j in seen] == [
        ("extract_frames", "RUNNING", "session s1 · 20 frames")
    ]
    assert [(j["kind"], j["state"]) for j in _list(client)["finished"]] == [("extract_frames", "COMPLETED")]


def test_a_failed_recommendation_is_listed_as_failed(client, register_project, monkeypatch):
    from litpose_app.routes import configs

    register_project("p", views=[])
    monkeypatch.setattr(
        configs.subprocess, "run",
        lambda cmd, **k: subprocess.CompletedProcess(cmd, 1, "", "LP says no\n"),
    )
    resp = client.post(
        "/app/v0/rpc/recommendModelConfig",
        json={"projectKey": "p", "csvPaths": ["CollectedData.csv"], "viewNames": [], "videosDir": "videos"},
    )
    assert resp.status_code == 400
    (job,) = _list(client)["finished"]
    assert (job["kind"], job["state"], job["error"]) == ("recommend", "FAILED", "LP says no")
