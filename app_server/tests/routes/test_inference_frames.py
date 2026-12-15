"""'Frames at a time' in Run inference: the automatic value, and the value a run uses (#224)."""

from __future__ import annotations

import json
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


def _model(data_dir: Path, name: str) -> Path:
    d = data_dir / "models" / name
    d.mkdir(parents=True)
    (d / "config.yaml").write_text(yaml.safe_dump({"model": {"model_type": "heatmap"}}))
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


@pytest.mark.parametrize("frames, expected", [(12, ["--initial_batch_size", "12"]), (None, [])])
def test_a_run_starts_from_the_frames_given(client, data_dir, monkeypatch, frames, expected):
    _model(data_dir, "m1")
    commands: list[list[str]] = []

    def fake_run(task_id: str, cmd: list[str]) -> int:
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
