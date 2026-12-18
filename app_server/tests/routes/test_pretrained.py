"""Ready-made models (Mighty Mouse): list, licence, download, add to a project, run, delete.

LP is never run here: ``pretrained.run_lp_helper`` (the one place the app asks LP about
published models) is replaced by a fake.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
import yaml

from litpose_app.routes import pretrained

BASE = "mightymouse-v14-base"
SMALL = "mightymouse-v14-small"


class FakeLp:
    """Stands in for LP's hub: which models exist, which are downloaded, and downloads."""

    def __init__(self):
        self.available = True
        self.cached: set[str] = set()
        self.downloads: list[str] = []
        self.fail_download: str | None = None
        self.info_timeouts: list[float | None] = []
        # More of what ``lp_hub.py info`` says (``files``, ``hf_org``).
        self.extra_info: dict = {}

    def __call__(self, *args: str, timeout: float | None = None) -> dict:
        if args[0] == "info":
            self.info_timeouts.append(timeout)
            if not self.available:
                return {"available": False}
            return {
                "available": True,
                "names": [BASE, SMALL],
                "cached": {n: n in self.cached for n in (BASE, SMALL)},
                **self.extra_info,
            }
        if args[0] == "download":
            name = args[1]
            self.downloads.append(name)
            if self.fail_download:
                raise RuntimeError(self.fail_download)
            self.cached.add(name)
            return {"path": f"/hf/{name}"}
        raise AssertionError(args)


@pytest.fixture
def lp(monkeypatch) -> FakeLp:
    fake = FakeLp()
    monkeypatch.setattr(pretrained, "run_lp_helper", fake)
    pretrained.reset_state()
    yield fake
    pretrained.reset_state()


@pytest.fixture
def data_dir(register_project) -> Path:
    return register_project("p", views=[], keypoints=["nose", "tail"])


def _models(client) -> list[dict]:
    resp = client.post("/app/v0/rpc/listModels", json={"projectKey": "p"})
    assert resp.status_code == 200
    return resp.json()["models"]


def _catalog(client) -> dict:
    resp = client.post("/app/v0/rpc/listPretrainedModels", json={})
    assert resp.status_code == 200
    return resp.json()


def _wait_download(client, name: str) -> dict:
    for _ in range(200):
        entry = next(m for m in _catalog(client)["models"] if m["name"] == name)
        if not entry["downloading"]:
            return entry
        time.sleep(0.01)
    raise AssertionError("download did not finish")


def test_folder_with_pretrained_yaml_is_listed_as_ready_made(client, data_dir):
    d = data_dir / "models" / BASE
    d.mkdir(parents=True)
    (d / "pretrained.yaml").write_text(yaml.safe_dump({"model": BASE}))

    (entry,) = _models(client)
    assert entry["model_relative_path"] == BASE
    assert entry["model_kind"] == "pretrained"
    assert entry["pretrained_name"] == BASE


def test_catalog_offers_base_then_small_with_base_as_default(client, lp):
    lp.cached.add(SMALL)
    cat = _catalog(client)
    assert cat["available"] is True
    assert cat["license_accepted"] is False
    assert [(m["name"], m["is_default"], m["downloaded"]) for m in cat["models"]] == [
        (BASE, True, False),
        (SMALL, False, True),
    ]
    assert [m["size_mb"] for m in cat["models"]] == [345, 87]
    assert cat["models"][0]["license_name"] == "CC BY-NC 4.0"


def test_catalog_is_unavailable_with_lp_older_than_2_5(client, lp):
    lp.available = False
    assert _catalog(client) == {
        "available": False, "license_accepted": False, "models": [], "error": None,
    }


def test_catalog_says_why_when_lp_could_not_be_asked_and_asks_again_a_minute_later(
    client, monkeypatch
):
    calls = []
    clock = [1000.0]

    def broken(*args, timeout=None):
        calls.append(args)
        raise RuntimeError("ImportError: libcudnn.so.9")

    monkeypatch.setattr(pretrained, "run_lp_helper", broken)
    monkeypatch.setattr(pretrained, "_now", lambda: clock[0])
    pretrained.reset_state()
    cat = _catalog(client)
    assert cat["available"] is False
    assert "libcudnn" in cat["error"]
    clock[0] += 30
    assert "libcudnn" in _catalog(client)["error"]
    assert len(calls) == 1  # page loads within the minute don't each import torch
    clock[0] += 31
    _catalog(client)
    assert len(calls) == 2
    pretrained.reset_state()


def test_adding_says_lp_could_not_be_asked_rather_than_to_update_it(client, monkeypatch):
    def broken(*args, timeout=None):
        raise RuntimeError("ImportError: libcudnn.so.9")

    monkeypatch.setattr(pretrained, "run_lp_helper", broken)
    pretrained.reset_state()
    resp = client.post(
        "/app/v0/rpc/downloadPretrainedModel", json={"name": BASE, "acceptLicense": True}
    )
    assert resp.status_code == 400
    assert "Could not ask Lightning Pose" in resp.json()["detail"]
    assert "libcudnn" in resp.json()["detail"]
    assert "2.5.0" not in resp.json()["detail"]
    pretrained.reset_state()


def test_the_ask_has_a_time_limit(client, lp):
    _catalog(client)
    assert lp.info_timeouts == [pretrained.INFO_TIMEOUT_S]


def test_a_helper_that_never_answers_is_stopped_after_its_time_limit(tmp_path, monkeypatch):
    """A hung torch/CUDA import or HF_HOME must not hold the ask (or the server) forever."""
    import psutil

    helper = tmp_path / "lp_hub.py"
    helper.write_text(
        "import subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "time.sleep(60)\n"
    )
    monkeypatch.setattr(pretrained, "_LP_HUB", helper)
    seen = []
    real_popen = pretrained.subprocess.Popen

    def popen(*a, **k):
        p = real_popen(*a, **k)
        seen.append(p)
        return p

    monkeypatch.setattr(pretrained.subprocess, "Popen", popen)
    start = time.monotonic()
    with pytest.raises(RuntimeError, match="did not answer within"):
        pretrained.run_lp_helper("info", timeout=1)
    assert time.monotonic() - start < 15
    assert pretrained.running_helpers() == []
    assert not psutil.pid_exists(seen[0].pid) or psutil.Process(seen[0].pid).status() == psutil.STATUS_ZOMBIE


def test_callers_wait_for_a_slow_ask_only_so_long(monkeypatch):
    """A slow LP must not hold the server's request threads: they answer "not yet"."""
    import threading

    release = threading.Event()

    def slow(*args, timeout=None):
        release.wait(10)
        return {"available": True, "names": [BASE], "cached": {BASE: False}}

    monkeypatch.setattr(pretrained, "run_lp_helper", slow)
    pretrained.reset_state()
    answer = pretrained._lp_info(wait=0.1)
    assert answer["available"] is False
    assert "not answered yet" in answer["error"]
    release.set()
    assert pretrained._lp_info()["names"] == [BASE]
    pretrained.reset_state()


def test_download_needs_the_licence_confirmed_once_per_computer(client, lp, override_config):
    resp = client.post("/app/v0/rpc/downloadPretrainedModel", json={"name": BASE})
    assert resp.status_code == 409
    assert lp.downloads == []

    resp = client.post(
        "/app/v0/rpc/downloadPretrainedModel", json={"name": BASE, "acceptLicense": True}
    )
    assert resp.status_code == 200
    assert _wait_download(client, BASE)["downloaded"] is True
    assert lp.downloads == [BASE]

    saved = json.loads((override_config.LP_SYSTEM_DIR / "accepted_licenses.json").read_text())
    assert list(saved) == ["cc-by-nc-4.0"]
    assert _catalog(client)["license_accepted"] is True

    # Confirmed once: the small model downloads without asking again.
    resp = client.post("/app/v0/rpc/downloadPretrainedModel", json={"name": SMALL})
    assert resp.status_code == 200
    assert _wait_download(client, SMALL)["downloaded"] is True


def test_failed_download_says_why_and_can_be_retried(client, lp):
    lp.fail_download = "Could not reach huggingface.co"
    client.post("/app/v0/rpc/downloadPretrainedModel", json={"name": BASE, "acceptLicense": True})
    entry = _wait_download(client, BASE)
    assert entry["downloaded"] is False
    assert "huggingface.co" in entry["error"]

    lp.fail_download = None
    client.post("/app/v0/rpc/downloadPretrainedModel", json={"name": BASE})
    entry = _wait_download(client, BASE)
    assert entry["downloaded"] is True
    assert entry["error"] is None


# What a failed ``lp_hub.py download`` really leaves behind: the error's frames, then its type.
HF_OFFLINE_TRACEBACK = """Traceback (most recent call last):
  File "/env/lib/python3.12/site-packages/huggingface_hub/_snapshot_download.py", line 400, in snapshot_download
    raise LocalEntryNotFoundError(
huggingface_hub.errors.LocalEntryNotFoundError: Got: ConnectError: [Errno 111] Connection refused"""


def test_failed_download_says_plainly_what_to_do_next(client, lp):
    lp.fail_download = HF_OFFLINE_TRACEBACK
    client.post("/app/v0/rpc/downloadPretrainedModel", json={"name": BASE, "acceptLicense": True})
    error = _wait_download(client, BASE)["error"]
    assert "Connection refused" in error
    assert "huggingface.co" in error and "HF_HOME" in error
    assert 'File "' not in error and "Traceback" not in error


def test_the_helper_s_own_error_line_is_what_the_server_reports(monkeypatch, tmp_path):
    helper = tmp_path / "lp_hub.py"
    helper.write_text(
        "import sys\n"
        f"sys.stderr.write({HF_OFFLINE_TRACEBACK!r})\n"
        "print('{\"error\": \"LocalEntryNotFoundError: offline\"}')\n"
        "sys.exit(1)\n"
    )
    monkeypatch.setattr(pretrained, "_LP_HUB", helper)
    with pytest.raises(RuntimeError) as exc:
        pretrained.run_lp_helper("download", BASE)
    assert str(exc.value) == "LocalEntryNotFoundError: offline"


def test_listprojects_counts_ready_made_models(client, data_dir):
    from litpose_app.pretrained_model import write_pretrained

    write_pretrained(data_dir / "models" / BASE, BASE)
    resp = client.post("/app/v0/rpc/listProjects")
    (p,) = [p for p in resp.json()["projects"] if p["project_key"] == "p"]
    assert p["stats"]["model_count"] == 1


def test_only_fixed_names_the_app_knows_can_be_downloaded(client, lp):
    for name in ("mightymouse", "../evil"):
        resp = client.post(
            "/app/v0/rpc/downloadPretrainedModel", json={"name": name, "acceptLicense": True}
        )
        assert resp.status_code == 400
    assert lp.downloads == []


def test_add_writes_only_pretrained_yaml_and_lists_it(client, lp, data_dir):
    resp = client.post(
        "/app/v0/rpc/addPretrainedModel", json={"projectKey": "p", "name": BASE}
    )
    assert resp.status_code == 409  # licence not confirmed yet

    resp = client.post(
        "/app/v0/rpc/addPretrainedModel",
        json={"projectKey": "p", "name": BASE, "acceptLicense": True},
    )
    assert resp.status_code == 200
    folder = data_dir / "models" / BASE
    assert sorted(p.name for p in folder.iterdir()) == ["pretrained.yaml"]
    assert yaml.safe_load((folder / "pretrained.yaml").read_text()) == {"model": BASE}
    assert [m["pretrained_name"] for m in _models(client)] == [BASE]

    # Adding again is harmless.
    again = client.post("/app/v0/rpc/addPretrainedModel", json={"projectKey": "p", "name": BASE})
    assert again.status_code == 200


def test_add_refuses_a_folder_of_the_same_name_that_is_something_else(client, lp, data_dir):
    trained = data_dir / "models" / BASE
    trained.mkdir(parents=True)
    (trained / "config.yaml").write_text("model: {}\n")
    resp = client.post(
        "/app/v0/rpc/addPretrainedModel",
        json={"projectKey": "p", "name": BASE, "acceptLicense": True},
    )
    assert resp.status_code == 409
    assert not (trained / "pretrained.yaml").exists()


def test_delete_removes_the_project_folder_only(client, lp, data_dir, tmp_path, monkeypatch):
    hf_cache = tmp_path / "hf"
    (hf_cache / "weights").mkdir(parents=True)
    monkeypatch.setenv("HF_HOME", str(hf_cache))
    client.post(
        "/app/v0/rpc/addPretrainedModel",
        json={"projectKey": "p", "name": BASE, "acceptLicense": True},
    )
    resp = client.post(
        "/app/v0/rpc/deleteModel",
        json={"projectKey": "p", "modelRelativePath": BASE, "confirmModelPath": BASE},
    )
    assert resp.status_code == 200
    assert not (data_dir / "models" / BASE).exists()
    assert (hf_cache / "weights").is_dir()
    assert _models(client) == []


def _project(data_dir: Path, views: list[str] | None = None):
    from litpose_app.datatypes import Project, ProjectConfig, ProjectPaths

    return Project(
        project_key="p",
        paths=ProjectPaths(data_dir=data_dir),
        config=ProjectConfig(view_names=views or []),
    )


def test_inference_runs_the_published_name_into_the_project_folder(data_dir):
    from litpose_app.routes.inference import _build_infer_plan, _predict_command

    folder = data_dir / "models" / BASE
    from litpose_app.pretrained_model import write_pretrained

    write_pretrained(folder, BASE)
    (step,) = _build_infer_plan(
        _project(data_dir), [BASE], [], video_relative_paths=["videos/s1.mp4"],
        accepted_licenses={"cc-by-nc-4.0"},
    ).steps
    cmd = _predict_command(step, "gpu")
    i = cmd.index(BASE)
    assert cmd[i + 1] == str((data_dir / "videos" / "s1.mp4").resolve())
    assert cmd[cmd.index("--output-dir") + 1] == str(folder.resolve())
    assert str(folder.resolve()) not in cmd[:i + 1]


def test_inference_skips_a_ready_made_model_until_the_licence_is_confirmed_here(data_dir):
    from litpose_app.pretrained_model import write_pretrained
    from litpose_app.routes.inference import _build_infer_plan

    write_pretrained(data_dir / "models" / BASE, BASE)
    plan = _build_infer_plan(
        _project(data_dir), [BASE], [], video_relative_paths=["videos/s1.mp4"]
    )
    assert plan.steps == []
    assert plan.blocked == [f"{BASE} skipped: accept its licence on the Models page first"]


def test_inference_runs_each_view_of_a_multiview_session(data_dir):
    from litpose_app.pretrained_model import write_pretrained
    from litpose_app.routes.inference import _build_infer_plan, _predict_command

    write_pretrained(data_dir / "models" / BASE, BASE)
    (step,) = _build_infer_plan(
        _project(data_dir, ["top", "side"]), [BASE], [],
        video_relative_paths=["videos/s1_top.mp4", "videos/s1_side.mp4"],
        accepted_licenses={"cc-by-nc-4.0"},
    ).steps
    cmd = _predict_command(step, "gpu")
    assert [Path(a).name for a in cmd if a.endswith(".mp4")] == ["s1_top.mp4", "s1_side.mp4"]


def test_inference_refuses_a_name_the_app_does_not_offer(data_dir):
    """A hand-edited pretrained.yaml can't run LP's moving alias or an unknown model."""
    from litpose_app.pretrained_model import write_pretrained
    from litpose_app.routes.inference import _build_infer_plan

    for name in ("mightymouse", "mightymouse-v15-base"):
        write_pretrained(data_dir / "models" / name, name)
    plan = _build_infer_plan(
        _project(data_dir), ["mightymouse", "mightymouse-v15-base"], [],
        video_relative_paths=["videos/s1.mp4"], accepted_licenses={"cc-by-nc-4.0"},
    )
    assert plan.steps == []
    assert len(plan.blocked) == 2
    assert all("not a ready-made model this version of the app knows" in b for b in plan.blocked)


def test_predict_runs_where_no_folder_shares_the_published_name(data_dir, monkeypatch):
    """LP prefers a folder over a published name, so predict must not run where one exists."""
    from litpose_app.pretrained_model import write_pretrained
    from litpose_app.routes.inference import _build_infer_plan, _predict_cwd

    write_pretrained(data_dir / "models" / BASE, BASE)
    monkeypatch.chdir(data_dir / "models")  # e.g. the app was started in the models folder
    (step,) = _build_infer_plan(
        _project(data_dir), [BASE], [], video_relative_paths=["videos/s1.mp4"],
        accepted_licenses={"cc-by-nc-4.0"},
    ).steps
    cwd = Path(_predict_cwd(step))
    assert cwd.is_dir()
    assert not (cwd / BASE).exists()


def test_an_eks_model_cannot_have_a_ready_made_member(client, data_dir):
    from litpose_app.pretrained_model import write_pretrained

    write_pretrained(data_dir / "models" / BASE, BASE)
    resp = client.post(
        "/app/v0/rpc/createEksModel",
        json={"projectKey": "p", "modelName": "eks", "members": [{"id": BASE}],
              "view_names": [], "smoother": "linear"},
    )
    assert resp.status_code == 400
    assert not (data_dir / "models" / "eks").exists()


def test_lp_is_asked_once_for_callers_at_the_same_time(monkeypatch):
    """Start-up and the first Models page visit must not each start a torch import."""
    import threading

    calls = []

    def slow(*args, timeout=None):
        calls.append(args)
        time.sleep(0.3)
        return {"available": True, "names": [BASE], "cached": {BASE: False}}

    monkeypatch.setattr(pretrained, "run_lp_helper", slow)
    pretrained.reset_state()
    answers = []
    threads = [
        threading.Thread(target=lambda: answers.append(pretrained._lp_info())) for _ in range(3)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(calls) == 1
    assert [a["names"] for a in answers] == [[BASE]] * 3
    pretrained.reset_state()


def test_callers_waiting_on_a_failed_ask_share_its_error_and_the_next_asks_again(monkeypatch):
    """...a minute later: until then the failure is the answer (no new torch import)."""
    import threading

    calls = []
    clock = [1000.0]
    monkeypatch.setattr(pretrained, "_now", lambda: clock[0])

    def broken(*args, timeout=None):
        calls.append(args)
        time.sleep(0.3)
        raise RuntimeError("ImportError: libcudnn.so.9")

    monkeypatch.setattr(pretrained, "run_lp_helper", broken)
    pretrained.reset_state()
    answers = []
    threads = [
        threading.Thread(target=lambda: answers.append(pretrained._lp_info())) for _ in range(3)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(calls) == 1
    assert all("libcudnn" in a["error"] for a in answers)
    assert "libcudnn" in pretrained._lp_info()["error"]
    assert len(calls) == 1
    clock[0] += pretrained.FAILED_ASK_KEPT_S + 1
    pretrained._lp_info()
    assert len(calls) == 2
    pretrained.reset_state()


def test_server_shutdown_stops_a_download_in_progress(monkeypatch, tmp_path):
    """A download (and anything it started) doesn't outlive the server (#217)."""
    import threading

    import psutil

    helper = tmp_path / "lp_hub.py"
    helper.write_text(
        "import subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "time.sleep(60)\n"
    )
    monkeypatch.setattr(pretrained, "_LP_HUB", helper)
    errors = []

    def download():
        try:
            pretrained.run_lp_helper("download", BASE)
        except RuntimeError as e:
            errors.append(e)

    t = threading.Thread(target=download)
    t.start()
    for _ in range(100):
        procs = pretrained.running_helpers()
        if procs and psutil.Process(procs[0].pid).children():
            break
        time.sleep(0.05)
    (proc,) = pretrained.running_helpers()
    tree = [psutil.Process(proc.pid), *psutil.Process(proc.pid).children(recursive=True)]
    assert len(tree) == 2

    from litpose_app import main

    main._stop_background_processes(main.app)
    t.join(timeout=15)
    assert not t.is_alive() and errors
    assert not any(p.is_running() and p.status() != psutil.STATUS_ZOMBIE for p in tree)
    assert pretrained.running_helpers() == []


def test_predict_gets_absolute_video_paths_since_it_runs_in_the_model_folder(data_dir):
    from litpose_app.routes.inference import InferStep, _predict_command

    step = InferStep(
        kind="normal", model_dir=data_dir / "models" / BASE, session="s1",
        video_paths=[Path("videos/s1.mp4")], predict_args=["--output-dir", "x"],
        pretrained_name=BASE,
    )
    cmd = _predict_command(step, "gpu")
    assert str(Path("videos/s1.mp4").resolve()) in cmd
    assert "videos/s1.mp4" not in cmd


def test_downloaded_by_something_else_shows_as_downloaded_and_its_old_error_goes(
    client, lp, published_model_in_hf_cache
):
    """Inference (``litpose predict``) or another project's server may download the weights;
    a cleared cache makes them not downloaded again. The catalog looks each time."""
    import os

    files = ["config.yaml", "model.safetensors", "backbone_config.json"]
    lp.extra_info = {"files": files, "hf_org": "paninski-lab"}
    lp.fail_download = "Could not reach huggingface.co"
    client.post("/app/v0/rpc/downloadPretrainedModel", json={"name": BASE, "acceptLicense": True})
    entry = _wait_download(client, BASE)
    assert entry["downloaded"] is False and entry["error"]

    repo = Path(os.environ["LPA_TEST_HF_CACHE"]) / "paninski-lab" / BASE
    repo.mkdir(parents=True)
    for f in files:
        (repo / f).write_text("x")
    entry = next(m for m in _catalog(client)["models"] if m["name"] == BASE)
    assert entry["downloaded"] is True
    assert entry["error"] is None

    (repo / "model.safetensors").unlink()
    entry = next(m for m in _catalog(client)["models"] if m["name"] == BASE)
    assert entry["downloaded"] is False


def test_a_ready_made_eks_member_in_a_hand_edited_ensemble_is_skipped_with_a_reason(data_dir):
    from litpose_app.pretrained_model import write_pretrained
    from litpose_app.routes.inference import _build_infer_plan

    write_pretrained(data_dir / "models" / BASE, BASE)
    eks = data_dir / "models" / "eks"
    eks.mkdir()
    (eks / "ensemble.yaml").write_text(yaml.safe_dump({"members": [{"id": BASE}]}))
    plan = _build_infer_plan(
        _project(data_dir), ["eks"], [], video_relative_paths=["videos/s1.mp4"],
        accepted_licenses={"cc-by-nc-4.0"},
    )
    assert [s.kind for s in plan.steps] == ["eks"]
    assert plan.blocked == [f"{BASE} skipped: a ready-made model can't be an EKS member"]
