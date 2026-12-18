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
from litpose_app.routes import jobs as jobs_route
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
    jobs_route.reset_cache()
    # Each request reads the disk: the tests change it between requests.
    monkeypatch.setattr(jobs_route, "SCAN_KEPT_S", 0.0)
    monkeypatch.setattr(gpu_lock, "GPU_LOCK_PATH", str(tmp_path / "gpu.lock"))
    monkeypatch.setattr(gpu_lock, "GPU_TASK_PATH", str(tmp_path / "gpu_task.json"))
    yield
    jobs.reset()
    jobs_route.reset_cache()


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
    assert _list(client) == {"gpu": None, "jobs": [], "finished": [], "errors": []}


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
        # "Training" is the kind already; a run that simply trains has no second label.
        assert run["message"] is None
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


def test_stop_refuses_and_writes_nothing_when_the_live_pid_is_not_the_run(client, models, tmp_path):
    model_dir = _model(models, "m1", {"status": "PENDING"})
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], cwd=str(elsewhere))
    try:
        (model_dir / "train_status.json").write_text(json.dumps({"status": "TRAINING", "pid": other.pid}))
        resp = client.post("/app/v0/rpc/stopJob", json={"id": "train:mice:m1"})
        assert resp.status_code == 409
        assert "Could not confirm" in resp.json()["detail"]
        assert other.poll() is None, "a process outside the model folder was stopped"
        # Not recorded as stopped while something may still be training.
        assert _status(model_dir)["status"] == "TRAINING"
        assert _list(client)["finished"] == []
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
        # Asked for now, not started: Started is when it gets the GPU.
        assert listed[task_id]["queuedAt"] is not None
        assert listed[task_id]["startedAt"] is None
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


# Stands in for a run that completes while Stop waits for it: on SIGTERM it writes
# COMPLETED (as LP does at the end of training, merging into the file) and exits.
COMPLETES_ON_TERM = """
import json, signal, sys, time
def done(*_):
    s = json.load(open("train_status.json")); s["status"] = "COMPLETED"
    json.dump(s, open("train_status.json", "w")); sys.exit(0)
signal.signal(signal.SIGTERM, done)
open("ready", "w").write("1")
time.sleep(60)
"""


def test_a_run_that_completes_while_stop_waits_stays_completed(client, models):
    model_dir = _model(models, "m1", {"status": "PENDING"})
    proc = subprocess.Popen([sys.executable, "-c", COMPLETES_ON_TERM], cwd=str(model_dir))
    try:
        assert _wait_for(lambda: (model_dir / "ready").exists())
        (model_dir / "train_status.json").write_text(json.dumps({"status": "EVALUATING", "pid": proc.pid}))
        assert client.post("/app/v0/rpc/stopJob", json={"id": "train:mice:m1"}).status_code == 200
        proc.wait(timeout=10)
        assert _status(model_dir)["status"] == "COMPLETED"
    finally:
        if proc.poll() is None:
            proc.kill()


def test_stop_while_a_scheduler_holds_the_project_lock_says_try_again(client, models, monkeypatch):
    model_dir = _model(models, "m1", {"status": "PENDING"})
    monkeypatch.setattr(jobs_route, "SCHEDULER_LOCK_WAIT_S", 0.2)
    lock = portalocker.Lock(str(models / "scheduler.lock"), mode="a", timeout=0)
    lock.acquire()
    try:
        resp = client.post("/app/v0/rpc/stopJob", json={"id": "train:mice:m1"})
        assert resp.status_code == 409
        assert _status(model_dir)["status"] == "PENDING"
    finally:
        lock.release()


def test_a_pending_run_launched_while_stop_waits_is_stopped_as_running(client, models):
    """The scheduler launches the run while it holds the lock; Stop then reads it again
    and ends the process that was launched."""
    model_dir = _model(models, "m1", {"status": "PENDING"})
    lock = portalocker.Lock(str(models / "scheduler.lock"), mode="a", timeout=0)
    lock.acquire()
    launched: list[subprocess.Popen] = []

    def scheduler_launches():
        time.sleep(0.5)
        proc = subprocess.Popen([sys.executable, "-c", TRAINING_STANDIN], cwd=str(model_dir))
        launched.append(proc)
        assert _wait_for(lambda: (model_dir / "train_pids.txt").exists())
        (model_dir / "train_status.json").write_text(json.dumps({"status": "STARTED", "pid": proc.pid}))
        lock.release()

    t = threading.Thread(target=scheduler_launches)
    t.start()
    pids: list[int] = []
    try:
        assert client.post("/app/v0/rpc/stopJob", json={"id": "train:mice:m1"}).status_code == 200
        t.join()
        pids = [int(p) for p in (model_dir / "train_pids.txt").read_text().split()]
        assert _wait_for(lambda: all(_gone(p) for p in pids)), "the launched run is still training"
        assert _status(model_dir)["status"] == "CANCELED"
    finally:
        t.join()
        for pid in pids or [p.pid for p in launched]:
            if not _gone(pid):
                psutil.Process(pid).kill()


def test_finished_models_cost_no_config_reads(client, models, monkeypatch):
    """listJobs reads config.yaml only for pending and running runs, and again only when
    it changes, so the cost doesn't grow with the number of finished models."""
    reads: list[Path] = []
    real = jobs_route._training_inputs.__globals__["yaml"].safe_load
    monkeypatch.setattr(jobs_route.yaml, "safe_load", lambda text: reads.append(1) or real(text))

    _model(models, "queued", {"status": "PENDING"})
    for i in range(5):
        _model(models, f"done{i}", {"status": "COMPLETED"})
    _list(client)
    few = len(reads)
    assert few == 1

    for i in range(5, 60):
        _model(models, f"done{i}", {"status": "FAILED" if i % 2 else "CANCELED"})
    reads.clear()
    jobs_route.reset_scan()
    jobs_route._inputs_cache.clear()
    _list(client)
    assert len(reads) == few, "finished models' configs were read"

    # Unchanged configs are not parsed again.
    reads.clear()
    _list(client)
    assert reads == []


def test_callers_within_a_second_share_one_scan(client, models, monkeypatch):
    monkeypatch.setattr(jobs_route, "SCAN_KEPT_S", 60.0)
    scans: list[int] = []
    real = jobs_route._scan_training
    monkeypatch.setattr(jobs_route, "_scan_training", lambda rc: scans.append(1) or real(rc))
    _list(client)
    _list(client)
    assert len(scans) == 1


@pytest.mark.skipif(os.geteuid() == 0 if hasattr(os, "geteuid") else True, reason="needs POSIX permissions, not root")
def test_an_unreadable_project_is_reported_and_the_others_still_listed(client, register_project):
    good = register_project("good") / "models"
    good.mkdir()
    _model(good, "queued", {"status": "PENDING"})
    bad = register_project("bad") / "models"
    bad.mkdir()
    bad.chmod(0)
    try:
        listed = _list(client)
        assert [j["id"] for j in listed["jobs"]] == ["train:good:queued"]
        assert len(listed["errors"]) == 1 and "bad" in listed["errors"][0]
    finally:
        bad.chmod(0o755)


def test_this_servers_inference_holding_the_gpu_after_stop_is_still_ours(client, models):
    """After Stop the job leaves the list while its thread still holds the lock: the
    lock's PID says it is this server's, not another's."""
    Path(gpu_lock.GPU_TASK_PATH).write_text(json.dumps({
        "type": "inference", "taskId": "stopped-task", "projectKey": "mice",
        "pid": os.getpid(), "startedAt": 1.0,
    }))
    assert _list(client)["gpu"]["ours"] is True


def test_a_training_holder_not_listed_here_is_another_servers(client, models):
    """A run from a project this server doesn't know (another projects list) has no row
    here, so it shows as held by another server rather than as nothing."""
    holder = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        Path(gpu_lock.GPU_TASK_PATH).write_text(json.dumps({
            "type": "training", "taskId": "train:elsewhere:m9", "projectKey": "elsewhere",
            "pid": holder.pid, "startedAt": 1.0,
        }))
        assert _list(client)["gpu"]["ours"] is False
    finally:
        holder.kill()
        holder.wait()


def test_a_pose_model_waiting_on_a_detector_names_it(client, models):
    _model(models, "det", {"status": "TRAINING", "pid": None})
    pose = _model(models, "pose", {"status": "PENDING"})
    (pose / "cropzoom.yaml").write_text("detector: det\ncrop_size: 128\n")
    (job,) = [j for j in _list(client)["jobs"] if j["model"] == "pose"]
    assert job["waitsOn"] == "det"
    assert job["message"] == "Waiting for detector det"


def test_a_stop_after_ffmpeg_finished_keeps_the_output(client, register_project, monkeypatch):
    from litpose_app.routes import videos as videos_mod

    data_dir = register_project("demo")
    src = data_dir / "videos" / "run_camA.mp4"
    src.parent.mkdir(parents=True)
    src.write_bytes(b"original")
    monkeypatch.setattr(videos_mod, "_ffprobe_total_frames", lambda p: 1)
    tmp = videos_mod._in_place_temp_path(src)
    finished = threading.Event()
    go_on = threading.Event()

    class DoneFfmpeg:
        def __init__(self, cmd, stdout=None, stderr=None, text=None):
            Path(cmd[-1]).write_bytes(b"transcoded")
            self.returncode = 0
            self.stderr = self._lines()

        def _lines(self):
            finished.set()
            go_on.wait(10)
            return iter(())

        def terminate(self):
            pass

        def wait(self):
            return 0

    import subprocess as _subprocess

    monkeypatch.setattr(_subprocess, "Popen", DoneFfmpeg)
    fut = videos_mod._start_transcode_background(
        src.name, src, tmp, status_key=str(src), project_key="demo",
        finalize=lambda: videos_mod._replace_with_transcode(src, tmp),
    )
    assert finished.wait(10)
    (job,) = _list(client)["jobs"]
    client.post("/app/v0/rpc/stopJob", json={"id": job["id"]})
    go_on.set()
    fut.result(timeout=10)
    assert src.read_bytes() == b"transcoded"
    assert videos_mod.get_or_create_status(str(src)).transcodeStatus == "DONE"


def test_a_job_starts_when_it_runs_not_when_it_was_asked_for():
    jobs.register("i1", jobs.JobKind.INFERENCE, state=jobs.JobState.WAITING)
    (job,) = jobs.active()
    assert job.startedAt is None and job.queuedAt is not None
    time.sleep(0.01)
    jobs.update("i1", state=jobs.JobState.RUNNING)
    assert job.startedAt > job.queuedAt
    # Kinds that run at once start when asked for.
    jobs.register("x1", jobs.JobKind.EXTRACT_FRAMES)
    x = jobs.get("x1")
    assert x.startedAt == x.queuedAt
