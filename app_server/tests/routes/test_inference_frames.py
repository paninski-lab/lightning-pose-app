"""'Frames at a time' in Run inference: the automatic value, and the value a run uses (#224)."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from pathlib import Path

import pytest
import yaml

from litpose_app.routes import inference
from litpose_app.utils import predict_batch


@pytest.fixture(autouse=True)
def cache_file(tmp_path, monkeypatch):
    monkeypatch.setenv("LITPOSE_PREDICT_BATCH_SIZE_CACHE", str(tmp_path / "cache.json"))


@pytest.fixture
def data_dir(register_project) -> Path:
    data_dir = register_project("p")
    (data_dir / "project.yaml").write_text(
        yaml.safe_dump({"view_names": [], "keypoint_names": ["nose"]})
    )
    (data_dir / "videos").mkdir()
    (data_dir / "videos" / "s1.mp4").touch()
    return data_dir


def _model(data_dir: Path, name: str, backbone: str = "resnet50") -> Path:
    d = data_dir / "models" / name
    d.mkdir(parents=True)
    (d / "config.yaml").write_text(
        yaml.safe_dump({"model": {"model_type": "heatmap", "backbone": backbone}})
    )
    (d / "train_status.json").write_text(json.dumps({"status": "COMPLETED"}))
    return d


def _resolve(client, models: list[str]) -> dict:
    res = client.post(
        "/app/v0/inference/resolve",
        json={"projectKey": "p", "models": models, "sessions": [], "videoRelativePaths": ["videos/s1.mp4"]},
    )
    assert res.status_code == 200, res.text
    return res.json()


def test_without_cuda_the_automatic_value_is_8(client, data_dir, monkeypatch):
    monkeypatch.setattr(inference, "server_accelerator", lambda: "cpu")
    _model(data_dir, "m1")
    assert _resolve(client, ["m1"])["framesAtATime"] == 8


def test_with_cuda_the_automatic_value_is_what_last_worked_else_the_default(client, data_dir, monkeypatch):
    monkeypatch.setattr(inference, "server_accelerator", lambda: "gpu")
    m1 = _model(data_dir, "m1")
    assert _resolve(client, ["m1"])["framesAtATime"] == 96

    predict_batch.save_batch_size("gpu", m1, 32)
    assert _resolve(client, ["m1"])["framesAtATime"] == 32

    # Several models: the smallest, so none starts above what worked for it.
    _model(data_dir, "m2")
    assert _resolve(client, ["m1", "m2"])["framesAtATime"] == 32


@pytest.mark.parametrize(
    "backbone", ["vitb_dinov3", "vitb_sam2", "vitb_imagenet", "vits_dinov3", "vits_dino", "vitt_sam2"]
)
def test_with_cuda_a_vit_model_starts_at_32(client, data_dir, monkeypatch, backbone):
    """On a 12 GB card a ViT model filled it at 64 or 96, and under WSL/Windows the driver
    spilled into system memory instead of failing: ViT-B took 12 min instead of 12 s at 64,
    ViT-S 41 s instead of 7 s at 96 (Q-36, D-37)."""
    monkeypatch.setattr(inference, "server_accelerator", lambda: "gpu")
    _model(data_dir, "big", backbone=backbone)
    assert _resolve(client, ["big"])["framesAtATime"] == 32


@pytest.mark.parametrize("backbone", ["vitb_dinov3", "vits_dinov3"])
def test_a_remembered_size_above_32_is_not_used_for_a_vit_model(client, data_dir, monkeypatch, backbone):
    monkeypatch.setattr(inference, "server_accelerator", lambda: "gpu")
    big = _model(data_dir, "big", backbone=backbone)
    # 96 "worked" before: slowly, by spilling into system memory, so it was saved.
    predict_batch.save_batch_size("gpu", big, 96)
    assert _resolve(client, ["big"])["framesAtATime"] == 32
    # A smaller size that worked is still used.
    predict_batch.save_batch_size("gpu", big, 16)
    assert _resolve(client, ["big"])["framesAtATime"] == 16


def test_a_vit_detector_in_crop_and_zoom_starts_the_run_at_32(client, data_dir, monkeypatch):
    """LP runs the detector and the pose model together, with one --batch_size."""
    monkeypatch.setattr(inference, "server_accelerator", lambda: "gpu")
    _model(data_dir, "det", backbone="vitb_dinov3")
    pose = _model(data_dir, "pose", backbone="resnet50")
    (pose / "cropzoom.yaml").write_text(
        yaml.safe_dump({"detector": "det", "crop_size": 256, "anchor_keypoints": ["nose"]})
    )
    assert _resolve(client, ["pose"])["framesAtATime"] == 32


def test_convnets_and_cpu_are_unchanged(client, data_dir, monkeypatch):
    monkeypatch.setattr(inference, "server_accelerator", lambda: "gpu")
    _model(data_dir, "conv", backbone="resnet50")
    _model(data_dir, "eff", backbone="efficientnet_b0")
    assert _resolve(client, ["conv"])["framesAtATime"] == 96
    assert _resolve(client, ["eff"])["framesAtATime"] == 96
    monkeypatch.setattr(inference, "server_accelerator", lambda: "cpu")
    _model(data_dir, "big", backbone="vitb_dinov3")
    assert _resolve(client, ["big"])["framesAtATime"] == 8


@pytest.mark.parametrize("frames, expected", [(12, ["--initial_batch_size", "12"]), (None, [])])
def test_a_run_starts_from_the_frames_given(client, data_dir, monkeypatch, frames, expected):
    monkeypatch.setattr(inference, "server_accelerator", lambda: "cpu")
    _model(data_dir, "m1")
    commands: list[list[str]] = []

    def fake_run(task_id: str, cmd: list[str], cwd: str | None = None) -> int:
        commands.append(cmd)
        return 0

    monkeypatch.setattr(inference, "_run_subprocess_with_logging", fake_run)
    body = {"projectKey": "p", "models": ["m1"], "sessions": [], "videoRelativePaths": ["videos/s1.mp4"]}
    if frames is not None:
        body["framesAtATime"] = frames
    res = client.post("/app/v0/inference/task", json=body)
    assert res.status_code == 200, res.text
    inference._futures_by_task[res.json()["taskId"]].result(timeout=10)

    (cmd,) = commands
    # The server's answer is passed on, so the wrapper doesn't import torch to ask again.
    i = cmd.index("--accelerator")
    assert cmd[i : i + 2] == ["--accelerator", "cpu"]
    assert ("--initial_batch_size" in cmd) == bool(expected)
    if expected:
        i = cmd.index("--initial_batch_size")
        assert cmd[i : i + 2] == expected


def test_frames_must_be_at_least_1(client, data_dir):
    _model(data_dir, "m1")
    res = client.post(
        "/app/v0/inference/task",
        json={"projectKey": "p", "models": ["m1"], "sessions": [], "videoRelativePaths": ["videos/s1.mp4"], "framesAtATime": 0},
    )
    assert res.status_code == 422


class _FakeRun:
    """Stands in for subprocess.run in server_accelerator: fails first if asked, slow."""

    def __init__(self, fail_first: bool = False):
        self.calls = 0
        self.fail_first = fail_first
        self.lock = threading.Lock()

    def __call__(self, *args, **kwargs):
        with self.lock:
            self.calls += 1
            n = self.calls
        time.sleep(0.2)
        if self.fail_first and n == 1:
            raise subprocess.TimeoutExpired("python", 300)
        return subprocess.CompletedProcess(args, 0, stdout="gpu\n", stderr="")


@pytest.fixture
def fresh_detection(monkeypatch):
    monkeypatch.setattr(inference, "_accelerator", None)


def test_accelerator_is_asked_once_for_concurrent_callers(monkeypatch, fresh_detection):
    fake = _FakeRun()
    monkeypatch.setattr(inference.subprocess, "run", fake)
    results: list[str] = []
    threads = [threading.Thread(target=lambda: results.append(inference.server_accelerator())) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results == ["gpu"] * 4
    assert fake.calls == 1


def test_a_failed_accelerator_check_is_not_remembered(monkeypatch, fresh_detection):
    fake = _FakeRun(fail_first=True)
    monkeypatch.setattr(inference.subprocess, "run", fake)
    assert inference.server_accelerator() == "cpu"
    assert inference.server_accelerator() == "gpu"
    assert inference.server_accelerator() == "gpu"
    assert fake.calls == 2


def test_the_device_is_asked_once_per_run(client, data_dir, monkeypatch):
    """Not once per step: a check that keeps failing would make every step wait."""
    asked: list[int] = []

    def counting() -> str:
        asked.append(1)
        return "gpu"

    monkeypatch.setattr(inference, "server_accelerator", counting)
    monkeypatch.setattr(inference, "_run_subprocess_with_logging", lambda task_id, cmd, cwd=None: 0)
    _model(data_dir, "m1")
    _model(data_dir, "m2")
    (data_dir / "videos" / "s2.mp4").touch()
    res = client.post(
        "/app/v0/inference/task",
        json={"projectKey": "p", "models": ["m1", "m2"], "sessions": [],
              "videoRelativePaths": ["videos/s1.mp4", "videos/s2.mp4"]},
    )
    assert res.status_code == 200, res.text
    inference._futures_by_task[res.json()["taskId"]].result(timeout=10)
    assert len(asked) == 1


def test_a_ready_made_vit_model_prefills_32_on_the_gpu(
    client, data_dir, monkeypatch, override_config, published_model_in_hf_cache
):
    from litpose_app.pretrained_model import write_pretrained

    (override_config.LP_SYSTEM_DIR / "accepted_licenses.json").write_text(
        json.dumps({"cc-by-nc-4.0": {"accepted_at": "2026-12-15T00:00:00"}})
    )
    published_model_in_hf_cache("mightymouse-v14-base", "vitb_dinov3")
    monkeypatch.setattr(inference, "server_accelerator", lambda: "gpu")
    write_pretrained(data_dir / "models" / "mightymouse-v14-base", "mightymouse-v14-base")
    assert _resolve(client, ["mightymouse-v14-base"])["framesAtATime"] == 32


def test_a_ready_made_model_not_downloaded_here_yet_still_prefills_32_on_the_gpu(
    client, data_dir, monkeypatch, override_config, published_model_in_hf_cache
):
    """A copied project on a new computer: LP's config.yaml isn't cached, and the server
    never fetches it; the run would start at 32, so the field must not say 96."""
    from litpose_app.pretrained_model import write_pretrained

    (override_config.LP_SYSTEM_DIR / "accepted_licenses.json").write_text(
        json.dumps({"cc-by-nc-4.0": {"accepted_at": "2026-12-15T00:00:00"}})
    )
    published_model_in_hf_cache("other", "resnet50")  # nothing cached for Mighty Mouse
    monkeypatch.setattr(inference, "server_accelerator", lambda: "gpu")
    for name in ("mightymouse-v14-base", "mightymouse-v14-small"):
        write_pretrained(data_dir / "models" / name, name)
        assert _resolve(client, [name])["framesAtATime"] == 32
