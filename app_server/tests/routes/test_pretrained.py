"""Pre-trained models (Mighty Mouse) in inference-only projects: the family registry, licence,
download, create a project, add a size, run, delete.

LP is never run here: ``pretrained.run_lp_helper`` (the one place the app asks LP about
published models) is replaced by a fake.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
import yaml

from litpose_app.pretrained_families import FAMILIES, MIGHTY_MOUSE_KEYPOINTS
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
    """An inference-only Mighty Mouse project."""
    return register_project(
        "p", views=[], keypoints=list(MIGHTY_MOUSE_KEYPOINTS), pretrained="mightymouse"
    )


@pytest.fixture
def regular_dir(register_project) -> Path:
    return register_project("r", views=[], keypoints=["nose", "tail"])


def _models(client) -> list[dict]:
    resp = client.post("/app/v0/rpc/listModels", json={"projectKey": "p"})
    assert resp.status_code == 200
    return resp.json()["models"]


def _listing(client, project_key: str | None = None) -> dict:
    resp = client.post("/app/v0/rpc/listPretrainedFamilies", json={"projectKey": project_key})
    assert resp.status_code == 200
    return resp.json()


def _family(client, project_key: str | None = None) -> dict:
    (family,) = _listing(client, project_key)["families"]
    return family


def _size(client, name: str, project_key: str | None = None) -> dict:
    return next(s for s in _family(client, project_key)["sizes"] if s["name"] == name)


def _wait_download(client, name: str) -> dict:
    for _ in range(200):
        entry = _size(client, name)
        if not entry["downloading"]:
            return entry
        time.sleep(0.01)
    raise AssertionError("download did not finish")


def test_folder_with_pretrained_yaml_is_listed_as_pretrained(client, data_dir):
    d = data_dir / "models" / BASE
    d.mkdir(parents=True)
    (d / "pretrained.yaml").write_text(yaml.safe_dump({"model": BASE}))

    (entry,) = _models(client)
    assert entry["model_relative_path"] == BASE
    assert entry["model_kind"] == "pretrained"
    assert entry["pretrained_name"] == BASE


def test_registry_offers_mighty_mouse_base_then_small_with_its_keypoints(client, lp):
    lp.cached.add(SMALL)
    listing = _listing(client)
    assert listing["available"] is True
    (family,) = listing["families"]
    assert family["id"] == "mightymouse"
    assert family["license_name"] == "CC BY-NC 4.0"
    assert family["license_accepted"] is False
    assert family["single_view"] is True
    assert family["keypoint_names"] == list(MIGHTY_MOUSE_KEYPOINTS)
    assert [(s["name"], s["is_default"], s["downloaded"], s["offered"]) for s in family["sizes"]] == [
        (BASE, True, False, True),
        (SMALL, False, True, True),
    ]
    assert [s["size_mb"] for s in family["sizes"]] == [345, 87]


def test_mighty_mouse_keypoints_are_lp_2_5_0_s_42_names():
    """The dialog shows these before any download; LP's published config.yaml has them."""
    names = FAMILIES["mightymouse"].keypoint_names
    assert len(names) == 42 and len(set(names)) == 42
    assert names[:3] == ("eye_back_left", "eye_back_right", "eye_bottom_left")
    assert names[-1] == "d4_tip_right"


def test_registry_is_listed_but_nothing_offered_with_lp_older_than_2_5(client, lp):
    lp.available = False
    listing = _listing(client)
    assert listing["available"] is False and listing["error"] is None
    assert [s["offered"] for s in listing["families"][0]["sizes"]] == [False, False]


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
    listing = _listing(client)
    assert listing["available"] is False
    assert "libcudnn" in listing["error"]
    clock[0] += 30
    assert "libcudnn" in _listing(client)["error"]
    assert len(calls) == 1  # page loads within the minute don't each import torch
    clock[0] += 31
    _listing(client)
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
    _listing(client)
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
    assert _family(client)["license_accepted"] is True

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


def test_listprojects_counts_pretrained_models_and_names_the_family(client, data_dir):
    from litpose_app.pretrained_model import write_pretrained

    write_pretrained(data_dir / "models" / BASE, BASE)
    resp = client.post("/app/v0/rpc/listProjects")
    (p,) = [p for p in resp.json()["projects"] if p["project_key"] == "p"]
    assert p["stats"]["model_count"] == 1
    assert p["stats"]["pretrained"] == "mightymouse"
    assert p["stats"]["pretrained_title"] == "Mighty Mouse"
    assert p["stats"]["labeled_frames_count"] is None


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
    assert _size(client, BASE, "p")["in_project"] is True
    assert _size(client, SMALL, "p")["in_project"] is False
    # Not downloaded yet: adding starts the download.
    assert _wait_download(client, BASE)["downloaded"] is True
    assert lp.downloads == [BASE]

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


def test_inference_skips_a_pretrained_model_until_the_licence_is_confirmed_here(data_dir):
    from litpose_app.pretrained_model import write_pretrained
    from litpose_app.routes.inference import _build_infer_plan

    write_pretrained(data_dir / "models" / BASE, BASE)
    plan = _build_infer_plan(
        _project(data_dir), [BASE], [], video_relative_paths=["videos/s1.mp4"]
    )
    assert plan.steps == []
    assert plan.blocked == [
        f"{BASE} skipped: confirm the CC BY-NC 4.0 licence on the Models page first"
    ]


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
    assert all("not a pre-trained model this version of the app knows" in b for b in plan.blocked)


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


def test_an_eks_model_cannot_have_a_pretrained_member(client, regular_dir):
    """A project an older app turned regular (decision 6) may still hold one."""
    from litpose_app.pretrained_model import write_pretrained

    write_pretrained(regular_dir / "models" / BASE, BASE)
    resp = client.post(
        "/app/v0/rpc/createEksModel",
        json={"projectKey": "r", "modelName": "eks", "members": [{"id": BASE}],
              "view_names": [], "smoother": "linear"},
    )
    assert resp.status_code == 400
    assert not (regular_dir / "models" / "eks").exists()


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
    entry = _size(client, BASE)
    assert entry["downloaded"] is True
    assert entry["error"] is None

    (repo / "model.safetensors").unlink()
    entry = _size(client, BASE)
    assert entry["downloaded"] is False


def test_a_pretrained_eks_member_in_a_hand_edited_ensemble_is_skipped_with_a_reason(data_dir):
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
    assert plan.blocked == [f"{BASE} skipped: a pre-trained model can't be an EKS member"]


# -----------------------------
# Inference-only projects
# -----------------------------

def _create(client, tmp_path, **extra) -> object:
    body = {
        "projectKey": "mm",
        "data_dir": str(tmp_path / "mm"),
        "projectInfo": {"views": [], "keypoint_names": []},
        "pretrainedModel": BASE,
        **extra,
    }
    return client.post("/app/v0/rpc/CreateNewProject", json=body)


def test_create_writes_the_family_its_keypoints_and_the_model_and_starts_the_download(
    client, lp, tmp_path, override_config
):
    resp = _create(client, tmp_path, acceptLicense=True)
    assert resp.status_code == 200, resp.text
    data_dir = tmp_path / "mm"
    saved = yaml.safe_load((data_dir / "project.yaml").read_text())
    assert saved["pretrained"] == "mightymouse"
    assert saved["keypoint_names"] == list(MIGHTY_MOUSE_KEYPOINTS)
    assert saved["view_names"] == []
    assert saved["schema_version"] == 1
    # Nothing to train: no base model config for the Create Model dialog.
    assert not (data_dir / "configs").exists()
    assert yaml.safe_load((data_dir / "models" / BASE / "pretrained.yaml").read_text()) == {
        "model": BASE
    }
    assert _wait_download(client, BASE)["downloaded"] is True
    assert lp.downloads == [BASE]
    assert "cc-by-nc-4.0" in json.loads(
        (override_config.LP_SYSTEM_DIR / "accepted_licenses.json").read_text()
    )

    info = client.post("/app/v0/rpc/getProjectInfo", json={"projectKey": "mm"}).json()
    assert info["projectInfo"]["pretrained"] == "mightymouse"
    assert info["projectInfo"]["keypoint_names"] == list(MIGHTY_MOUSE_KEYPOINTS)


def test_create_with_the_model_downloaded_already_downloads_nothing(client, lp, tmp_path):
    lp.cached.add(BASE)
    assert _create(client, tmp_path, acceptLicense=True).status_code == 200
    assert _size(client, BASE)["downloading"] is False
    assert lp.downloads == []


def test_create_needs_the_licence_and_writes_nothing_without_it(client, lp, tmp_path):
    resp = _create(client, tmp_path)
    assert resp.status_code == 409
    assert not (tmp_path / "mm").exists()
    projects = client.post("/app/v0/rpc/listProjects").json()["projects"]
    assert all(p["project_key"] != "mm" for p in projects)


def test_create_refuses_other_keypoints_views_or_an_unknown_model(client, lp, tmp_path):
    bad = [
        {"projectInfo": {"views": [], "keypoint_names": ["nose"]}},
        {"projectInfo": {"views": ["top", "side"], "keypoint_names": []}},
        {"pretrainedModel": "mightymouse"},
        {"projectInfo": {"views": [], "pretrained": "mightymouse"}, "pretrainedModel": None},
    ]
    for extra in bad:
        resp = _create(client, tmp_path, acceptLicense=True, **extra)
        assert resp.status_code == 400, (extra, resp.text)
    assert not (tmp_path / "mm").exists()


def test_a_regular_project_is_created_as_before(client, tmp_path):
    resp = client.post(
        "/app/v0/rpc/CreateNewProject",
        json={"projectKey": "reg", "data_dir": str(tmp_path / "reg"),
              "projectInfo": {"views": [], "keypoint_names": ["nose"]}},
    )
    assert resp.status_code == 200
    saved = yaml.safe_load((tmp_path / "reg" / "project.yaml").read_text())
    assert "pretrained" not in saved
    assert (tmp_path / "reg" / "configs").is_dir()


def test_an_inference_only_project_stays_one_and_keeps_its_keypoints(client, data_dir):
    def update(info: dict):
        return client.post(
            "/app/v0/rpc/UpdateProjectConfig", json={"projectKey": "p", "projectInfo": info}
        )

    assert update({"pretrained": None}).status_code == 400
    assert update({"keypoint_names": ["nose"]}).status_code == 400
    assert update({"views": ["top", "side"]}).status_code == 400
    # The skeleton (drawing only) can change; the family stays.
    ok = update({"skeleton": [["nose_tip", "mouth"]]})
    assert ok.status_code == 200, ok.text
    saved = yaml.safe_load((data_dir / "project.yaml").read_text())
    assert saved["pretrained"] == "mightymouse"
    assert saved["skeleton"] == [["nose_tip", "mouth"]]


def test_a_regular_project_cannot_become_inference_only(client, regular_dir):
    resp = client.post(
        "/app/v0/rpc/UpdateProjectConfig",
        json={"projectKey": "r", "projectInfo": {"pretrained": "mightymouse"}},
    )
    assert resp.status_code == 400
    assert "pretrained" not in yaml.safe_load((regular_dir / "project.yaml").read_text())


def test_saving_settings_keeps_project_yaml_keys_this_app_does_not_know(client, regular_dir):
    """So a newer app's keys survive this one (an older one drops them, decision 6)."""
    path = regular_dir / "project.yaml"
    path.write_text(path.read_text() + "future_key: {a: 1}\n")
    resp = client.post(
        "/app/v0/rpc/UpdateProjectConfig",
        json={"projectKey": "r", "projectInfo": {"keypoint_names": ["nose", "tail", "ear"]}},
    )
    assert resp.status_code == 200
    saved = yaml.safe_load(path.read_text())
    assert saved["future_key"] == {"a": 1}
    assert saved["keypoint_names"] == ["nose", "tail", "ear"]


def test_an_inference_only_project_trains_nothing_and_has_no_eks(client, data_dir):
    train = client.post(
        "/app/v0/rpc/createTrainTask",
        json={"projectKey": "p", "modelName": "m", "configYaml": "model: {}\n"},
    )
    assert train.status_code == 400
    assert "inference only" in train.json()["detail"]
    eks = client.post(
        "/app/v0/rpc/createEksModel",
        json={"projectKey": "p", "modelName": "eks", "members": [{"id": BASE}],
              "view_names": [], "smoother": "linear"},
    )
    assert eks.status_code == 400
    assert not (data_dir / "models" / "m").exists()
    assert not (data_dir / "models" / "eks").exists()


def test_pretrained_models_are_added_only_to_an_inference_only_project(client, lp, regular_dir):
    resp = client.post(
        "/app/v0/rpc/addPretrainedModel",
        json={"projectKey": "r", "name": BASE, "acceptLicense": True},
    )
    assert resp.status_code == 400
    assert not (regular_dir / "models" / BASE).exists()


def test_a_project_lists_only_its_family(client, lp, data_dir, regular_dir):
    assert _family(client, "p")["id"] == "mightymouse"
    assert _listing(client, "r")["families"] == []


def test_a_download_whose_keypoints_differ_from_the_registry_says_so(client, lp, tmp_path):
    downloaded = tmp_path / "hf" / BASE
    downloaded.mkdir(parents=True)
    (downloaded / "config.yaml").write_text(
        yaml.safe_dump({"data": {"keypoint_names": ["nose", "tail"]}})
    )
    real = lp.__call__

    def fake(*args, timeout=None):
        result = real(*args, timeout=timeout)
        return {"path": str(downloaded)} if args[0] == "download" else result

    pretrained.run_lp_helper = fake  # restored by the lp fixture's monkeypatch
    client.post("/app/v0/rpc/downloadPretrainedModel", json={"name": BASE, "acceptLicense": True})
    entry = _wait_download(client, BASE)
    assert entry["downloaded"] is True
    assert "other keypoints" in entry["error"]
    # Still there on the next look: it isn't a download error that a cached copy clears.
    assert "other keypoints" in _size(client, BASE)["error"]


def test_matching_keypoints_in_the_download_are_fine(tmp_path):
    (tmp_path / "config.yaml").write_text(
        yaml.safe_dump({"data": {"keypoint_names": list(MIGHTY_MOUSE_KEYPOINTS)}})
    )
    assert pretrained.keypoint_mismatch(BASE, tmp_path) is None
    assert pretrained.keypoint_mismatch(BASE, tmp_path / "missing") is None


# -----------------------------
# Review of PR #254
# -----------------------------

def test_a_pretrained_model_cannot_be_renamed(client, data_dir):
    """The Pre-trained panel finds a size by its folder name: a renamed one would show Add,
    and Add would make a second copy."""
    from litpose_app.pretrained_model import write_pretrained

    write_pretrained(data_dir / "models" / BASE, BASE)
    resp = client.post(
        "/app/v0/rpc/renameModel",
        json={"projectKey": "p", "modelRelativePath": BASE, "newModelName": "mm"},
    )
    assert resp.status_code == 409
    assert (data_dir / "models" / BASE / "pretrained.yaml").is_file()
    assert not (data_dir / "models" / "mm").exists()


def test_an_inference_only_project_takes_no_other_models_and_no_label_data(
    client, data_dir, tmp_path
):
    trained = tmp_path / "trained"
    trained.mkdir()
    (trained / "config.yaml").write_text("model: {}\n")
    csv = tmp_path / "CollectedData.csv"
    csv.write_text("scorer,a\n")
    refused = {
        "importModelDirectory": client.post(
            "/app/v0/rpc/importModelDirectory",
            json={"projectKey": "p", "serverPath": str(trained)},
        ),
        "importModelUpload": client.post(
            "/app/v0/rpc/importModelUpload",
            data={"projectKey": "p"},
            files=[("files", ("trained/config.yaml", b"model: {}\n"))],
        ),
        "importLabelFile": client.post(
            "/app/v0/rpc/importLabelFile", json={"projectKey": "p", "serverPath": str(csv)}
        ),
        "importLabelUpload": client.post(
            "/app/v0/rpc/importLabelUpload",
            data={"projectKey": "p"},
            files={"file": ("CollectedData.csv", b"scorer,a\n")},
        ),
        "extractFrames": client.post(
            "/app/v0/rpc/extractFrames",
            json={
                "projectKey": "p",
                "session": {"views": [{"viewName": "unknown", "videoPath": "videos/s1.mp4"}]},
                "method": "random",
            },
        ),
        "save_mvframe": client.post(
            "/app/v0/rpc/save_mvframe",
            json={"projectKey": "p", "views": [], "unlabeledQueueDeletionOnly": True},
        ),
    }
    for route, resp in refused.items():
        assert resp.status_code == 400, (route, resp.status_code, resp.text)
        assert "inference only" in resp.json()["detail"], route
    assert not (data_dir / "models").exists() or not any((data_dir / "models").iterdir())
    assert not list(data_dir.glob("*.csv"))


def test_mismatched_keypoints_are_found_again_after_a_restart_and_block_inference(
    client, lp, data_dir, published_model_in_hf_cache
):
    """The weights stay in the download cache, so a restart downloads nothing again: the
    check reads LP's config.yaml there on each look, and inference skips the model."""
    import os

    from litpose_app.pretrained_model import write_pretrained
    from litpose_app.routes.inference import _build_infer_plan

    files = ["config.yaml", "model.safetensors", "backbone_config.json"]
    lp.extra_info = {"files": files, "hf_org": "paninski-lab"}
    repo = Path(os.environ["LPA_TEST_HF_CACHE"]) / "paninski-lab" / BASE
    repo.mkdir(parents=True)
    for f in files:
        (repo / f).write_text("x")
    (repo / "config.yaml").write_text(yaml.safe_dump({"data": {"keypoint_names": ["nose"]}}))

    pretrained.reset_state()  # a restart
    entry = _size(client, BASE)
    assert entry["downloaded"] is True
    assert "other keypoints" in entry["error"]

    write_pretrained(data_dir / "models" / BASE, BASE)
    plan = _build_infer_plan(
        _project(data_dir), [BASE], [], video_relative_paths=["videos/s1.mp4"],
        accepted_licenses={"cc-by-nc-4.0"},
    )
    assert plan.steps == []
    assert len(plan.blocked) == 1 and "other keypoints" in plan.blocked[0]

    # Matching names: no error, and it runs.
    (repo / "config.yaml").write_text(
        yaml.safe_dump({"data": {"keypoint_names": list(MIGHTY_MOUSE_KEYPOINTS)}})
    )
    assert _size(client, BASE)["error"] is None
    plan = _build_infer_plan(
        _project(data_dir), [BASE], [], video_relative_paths=["videos/s1.mp4"],
        accepted_licenses={"cc-by-nc-4.0"},
    )
    assert len(plan.steps) == 1 and plan.blocked == []


def test_create_refused_for_a_taken_model_folder_leaves_no_project(client, lp, tmp_path):
    taken = tmp_path / "mm" / "models" / BASE
    taken.mkdir(parents=True)
    (taken / "config.yaml").write_text("model: {}\n")
    resp = _create(client, tmp_path, acceptLicense=True)
    assert resp.status_code == 409
    assert not (tmp_path / "mm" / "project.yaml").exists()
    projects = client.post("/app/v0/rpc/listProjects").json()["projects"]
    assert all(p["project_key"] != "mm" for p in projects)
    assert lp.downloads == []
    # Once the folder is out of the way, the same create works.
    import shutil

    shutil.rmtree(taken)
    assert _create(client, tmp_path, acceptLicense=True).status_code == 200


def test_output_dir_is_absolute_for_a_project_with_a_relative_data_dir(data_dir, monkeypatch):
    """Predict runs inside the model folder, so a relative --output-dir would nest there."""
    from litpose_app.datatypes import Project, ProjectConfig, ProjectPaths
    from litpose_app.pretrained_model import write_pretrained
    from litpose_app.routes.inference import _build_infer_plan

    write_pretrained(data_dir / "models" / BASE, BASE)
    monkeypatch.chdir(data_dir.parent)
    project = Project(
        project_key="p",
        paths=ProjectPaths(data_dir=Path(data_dir.name)),
        config=ProjectConfig(view_names=[]),
    )
    (step,) = _build_infer_plan(
        project, [BASE], [], video_relative_paths=["videos/s1.mp4"],
        accepted_licenses={"cc-by-nc-4.0"},
    ).steps
    out = step.predict_args[step.predict_args.index("--output-dir") + 1]
    assert Path(out).is_absolute()
    assert Path(out) == (data_dir / "models" / BASE).resolve()


# -----------------------------
# Jobs screen (#250)
# -----------------------------

@pytest.fixture
def jobs_isolated(tmp_path, monkeypatch):
    from litpose_app import jobs
    from litpose_app.routes import jobs as jobs_route
    from litpose_app.utils import gpu_lock

    jobs.reset()
    jobs_route.reset_cache()
    monkeypatch.setattr(gpu_lock, "GPU_LOCK_PATH", str(tmp_path / "gpu.lock"))
    monkeypatch.setattr(gpu_lock, "GPU_TASK_PATH", str(tmp_path / "gpu_task.json"))
    yield
    jobs.reset()
    jobs_route.reset_cache()


def _jobs(client) -> dict:
    resp = client.post("/app/v0/rpc/listJobs", json={})
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_the_weights_download_is_a_job_on_the_jobs_screen(client, lp, data_dir, jobs_isolated):
    import threading

    release = threading.Event()
    real = lp.__call__

    def slow(*args, timeout=None):
        if args[0] == "download":
            assert release.wait(5)
        return real(*args, timeout=timeout)

    pretrained.run_lp_helper = slow  # restored by the lp fixture's monkeypatch
    resp = client.post(
        "/app/v0/rpc/addPretrainedModel",
        json={"projectKey": "p", "name": SMALL, "acceptLicense": True},
    )
    assert resp.status_code == 200

    (job,) = [j for j in _jobs(client)["jobs"] if j["kind"] == "download"]
    assert job["model"] == SMALL
    assert job["projectKey"] == "p"
    assert job["state"] == "RUNNING"
    assert job["gpu"] is False
    assert job["canStop"] is False
    assert "Mighty Mouse (Small)" in job["inputs"]

    release.set()
    _wait_download(client, SMALL)
    listed = _jobs(client)
    assert not [j for j in listed["jobs"] if j["kind"] == "download"]
    (done,) = [j for j in listed["finished"] if j["kind"] == "download"]
    assert done["state"] == "COMPLETED" and done["error"] is None


def test_a_failed_download_is_a_failed_job_that_says_why(client, lp, jobs_isolated):
    lp.fail_download = "Could not reach huggingface.co"
    client.post("/app/v0/rpc/downloadPretrainedModel", json={"name": BASE, "acceptLicense": True})
    _wait_download(client, BASE)
    (done,) = [j for j in _jobs(client)["finished"] if j["kind"] == "download"]
    assert done["state"] == "FAILED"
    assert "Could not download Mighty Mouse (Base)" in done["error"]
    assert done["projectKey"] is None
