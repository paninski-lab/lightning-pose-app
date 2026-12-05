"""Crop and zoom: creating a pose model on a detector, the size suggestion, renames."""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

KEYPOINTS = ["nose", "ear", "tail"]


@pytest.fixture
def data_dir(register_project) -> Path:
    data_dir = register_project("p", keypoints=KEYPOINTS)
    (data_dir / "project.yaml").write_text(
        yaml.safe_dump({"view_names": [], "keypoint_names": KEYPOINTS})
    )
    return data_dir


def _config(data_dir: Path, model_type: str = "heatmap", losses: list | None = None) -> dict:
    return {
        "data": {"data_dir": str(data_dir), "csv_file": "CollectedData.csv"},
        "model": {"model_type": model_type, "losses_to_use": losses or []},
    }


def model(data_dir: Path, name: str, status: str = "COMPLETED", cropzoom: dict | None = None, **kw) -> Path:
    d = data_dir / "models" / name
    d.mkdir(parents=True)
    (d / "config.yaml").write_text(yaml.safe_dump(_config(data_dir, **kw)))
    (d / "train_status.json").write_text(json.dumps({"status": status}))
    if cropzoom:
        (d / "cropzoom.yaml").write_text(yaml.safe_dump(cropzoom))
    return d


def _create(client, data_dir: Path, cropzoom: dict, name: str = "pose", **kw):
    return client.post(
        "/app/v0/rpc/createTrainTask",
        json={
            "projectKey": "p",
            "modelName": name,
            "configYaml": yaml.safe_dump(_config(data_dir, **kw)),
            "cropzoom": cropzoom,
        },
    )


CZ = {"detector": "det", "crop_size": 256, "anchor_keypoints": ["nose", "ear"]}


def test_create_writes_cropzoom_yaml(client, data_dir):
    model(data_dir, "det", status="TRAINING")
    assert _create(client, data_dir, CZ).status_code == 200
    saved = yaml.safe_load((data_dir / "models" / "pose" / "cropzoom.yaml").read_text())
    assert saved == {
        "detector": "det",
        "crop_ratio": None,
        "crop_size": 256,
        "anchor_keypoints": ["nose", "ear"],
        "detector_confidence_thresh": 0.5,
    }


@pytest.mark.parametrize(
    "setup, cropzoom, kw, code",
    [
        ("multiview", CZ, {}, 400),
        ("none", CZ, {}, 400),  # detector missing
        ("failed", CZ, {}, 400),
        ("context", CZ, {}, 400),
        ("ok", CZ, {"losses": ["pca_singleview"]}, 400),  # pose model not supervised
        ("ok", {**CZ, "crop_ratio": 2.0}, {}, 422),  # both box sizes
        ("ok", {**CZ, "detector_confidence_thresh": 1.0}, {}, 422),
    ],
)
def test_create_refuses_bad_settings(client, data_dir, setup, cropzoom, kw, code):
    if setup == "multiview":
        (data_dir / "project.yaml").write_text(
            yaml.safe_dump({"view_names": ["a", "b"], "keypoint_names": KEYPOINTS})
        )
    if setup in ("ok", "multiview"):
        model(data_dir, "det")
    elif setup == "failed":
        model(data_dir, "det", status="FAILED")
    elif setup == "context":
        model(data_dir, "det", model_type="heatmap_mhcrnn")
    assert _create(client, data_dir, cropzoom, **kw).status_code == code
    assert not (data_dir / "models" / "pose").exists()


def test_one_box_setting_per_detector(client, data_dir):
    model(data_dir, "det")
    model(data_dir, "pose1", cropzoom={**CZ, "detector_confidence_thresh": 0.5})
    assert _create(client, data_dir, {**CZ, "crop_size": 320}).status_code == 409
    assert _create(client, data_dir, CZ).status_code == 200


@pytest.mark.parametrize("status", ["FAILED", "CANCELED"])
def test_failed_pose_model_does_not_hold_the_box(client, data_dir, status):
    model(data_dir, "det")
    model(data_dir, "pose1", status=status, cropzoom=CZ)
    assert _create(client, data_dir, {**CZ, "crop_size": 320}).status_code == 200


def _broken(data_dir: Path) -> None:
    model(data_dir, "broken", cropzoom=CZ)
    (data_dir / "models" / "broken" / "cropzoom.yaml").write_text("detector: [unclosed\n")


def test_unreadable_cropzoom_yaml_does_not_block_create(client, data_dir, caplog):
    model(data_dir, "det")
    _broken(data_dir)
    assert _create(client, data_dir, CZ).status_code == 200
    assert "broken" in caplog.text
    assert "can't be protected from rename" in caplog.text


@pytest.mark.parametrize("name, code", [("plain", 200), ("broken", 409)])
def test_unreadable_cropzoom_yaml_does_not_block_rename(client, data_dir, caplog, name, code):
    """Other models rename; the broken one is still a crop-and-zoom model and stays put."""
    model(data_dir, "plain")
    _broken(data_dir)
    resp = client.post(
        "/app/v0/rpc/renameModel",
        json={"projectKey": "p", "modelRelativePath": name, "newModelName": "x"},
    )
    assert resp.status_code == code
    assert (data_dir / "models" / ("x" if code == 200 else name)).is_dir()


def test_list_models_includes_cropzoom(client, data_dir):
    model(data_dir, "det")
    model(data_dir, "pose", cropzoom=CZ)
    models = client.post("/app/v0/rpc/listModels", json={"projectKey": "p"}).json()["models"]
    by_name = {m["model_name"]: m for m in models}
    assert by_name["pose"]["cropzoom_config"]["detector"] == "det"
    assert by_name["det"]["cropzoom_config"] is None


@pytest.mark.parametrize("name", ["det", "pose"])
def test_rename_refused_for_detector_and_cropzoom_model(client, data_dir, name):
    model(data_dir, "det")
    model(data_dir, "pose", cropzoom=CZ)
    resp = client.post(
        "/app/v0/rpc/renameModel",
        json={"projectKey": "p", "modelRelativePath": name, "newModelName": "x"},
    )
    assert resp.status_code == 409
    assert (data_dir / "models" / name).is_dir()


def _labels(data_dir: Path, rows: dict[str, list[float]]) -> None:
    """A label file: each row is x, y per keypoint (NaN for unlabeled)."""
    cols = [("me", kp, c) for kp in KEYPOINTS for c in ("x", "y")]
    lines = [
        ",".join(["scorer"] + [c[0] for c in cols]),
        ",".join(["bodyparts"] + [c[1] for c in cols]),
        ",".join(["coords"] + [c[2] for c in cols]),
    ] + [",".join([img] + ["" if np.isnan(v) else str(v) for v in vals]) for img, vals in rows.items()]
    (data_dir / "CollectedData.csv").write_text("\n".join(lines) + "\n")
    (data_dir / "labeled-data").mkdir(exist_ok=True)
    for img in rows:
        cv2.imwrite(str(data_dir / img), np.zeros((400, 600, 3), np.uint8))


def test_suggest_crop_size_from_labels(client, data_dir):
    nan = float("nan")
    # Anchors nose and ear; centre is their mean. Needed side = 2 x the largest x/y
    # distance from the centre to any labeled keypoint.
    rows = {f"labeled-data/img{i}.png": [100, 100, 120, 100, 110, 100 + 40] for i in range(99)}
    rows["labeled-data/far.png"] = [100, 100, 120, 100, 110, 100 + 140]  # tail far away
    rows["labeled-data/none.png"] = [nan, nan, nan, nan, 300, 300]  # no anchors: ignored
    _labels(data_dir, rows)

    def suggest(crop_size=None):
        return client.post(
            "/app/v0/rpc/suggestCropSize",
            json={
                "projectKey": "p",
                "csvFile": "CollectedData.csv",
                "anchorKeypoints": ["nose", "ear"],
                "cropSize": crop_size,
            },
        ).json()

    got = suggest()
    # 99th percentile of 99 x 80 and 1 x 280 is 82 px; x 1.1 = 90.2; up to a multiple of 32.
    assert got["suggested_crop_size"] == 96
    assert got["coverage"] == {"nose": 1.0, "ear": 1.0, "tail": 0.99}

    # A typed size gets its own coverage; the suggestion is capped at the frame (400 px).
    assert suggest(64)["coverage"]["tail"] == 0.0
    rows["labeled-data/far.png"] = [100, 100, 120, 100, 110, 100 + 900]
    rows.update({f"labeled-data/big{i}.png": rows["labeled-data/far.png"] for i in range(5)})
    _labels(data_dir, rows)
    assert suggest()["suggested_crop_size"] == 400


def test_inference_runs_behind_the_detector_or_says_why_not(data_dir):
    from litpose_app.datatypes import Project, ProjectConfig, ProjectPaths
    from litpose_app.routes.inference import _build_infer_plan

    project = Project(project_key="p", paths=ProjectPaths(data_dir=data_dir), config=ProjectConfig(view_names=[]))
    det = model(data_dir, "det", status="TRAINING")
    model(data_dir, "pose", cropzoom=CZ)
    plan = _build_infer_plan(project, ["pose"], [], video_relative_paths=["videos/s1.mp4"])
    assert plan.steps == []
    assert plan.blocked == ["pose skipped: Detector model 'det' has not finished training."]

    (det / "train_status.json").write_text(json.dumps({"status": "COMPLETED"}))
    (step,) = _build_infer_plan(project, ["pose"], [], video_relative_paths=["videos/s1.mp4"]).steps
    assert step.predict_args == [
        "--detector", str(det), "--crop_size", "256", "--anchor_keypoints", "nose,ear",
        "--detector_confidence_thresh", "0.5",
    ]
