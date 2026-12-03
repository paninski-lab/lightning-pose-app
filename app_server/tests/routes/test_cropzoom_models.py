"""Crop and zoom from the Models page: creating detector and pose models, listing, renaming."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest
import yaml
from fastapi.testclient import TestClient

from litpose_app.cropzoom import DETECTOR_LABELS

KEYPOINTS = ["nose", "l_paw", "r_paw", "tailbase"]


def write_label_csv(path: Path, keypoints: list[str], rows: dict[str, list[float]]) -> None:
    """A label CSV in LP's format: scorer x bodypart x coord header, image path index."""
    columns = pd.MultiIndex.from_tuples(
        [("scorer", kp, c) for kp in keypoints for c in ("x", "y")],
        names=["scorer", "bodyparts", "coords"],
    )
    df = pd.DataFrame(list(rows.values()), index=list(rows.keys()), columns=columns)
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path)


def single_view_project(register_project) -> Path:
    data_dir = register_project("demo", views=[], keypoints=KEYPOINTS)
    write_label_csv(
        data_dir / "CollectedData.csv",
        KEYPOINTS,
        {
            "labeled-data/s1/img0.png": [1, 2, 3, 4, 5, 6, 7, 8],
            "labeled-data/s1/img1.png": [11, 12, 13, 14, 15, 16, 17, 18],
        },
    )
    return data_dir


def model_config(data_dir: Path, model_type: str = "heatmap", losses: list[str] | None = None) -> str:
    return yaml.safe_dump(
        {
            "data": {
                "data_dir": str(data_dir),
                "csv_file": "CollectedData.csv",
                "keypoint_names": KEYPOINTS,
                "num_keypoints": len(KEYPOINTS),
                "columns_for_singleview_pca": [0, 1, 2, 3],
            },
            "model": {"model_type": model_type, "losses_to_use": losses or []},
        }
    )


def make_model(data_dir: Path, name: str, status: str = "COMPLETED", **config) -> Path:
    model = data_dir / "models" / name
    model.mkdir(parents=True)
    (model / "config.yaml").write_text(model_config(data_dir, **config))
    (model / "train_status.json").write_text(json.dumps({"status": status}))
    return model


def create(client: TestClient, data_dir: Path, name: str, **extra):
    config = extra.pop("config", None) or model_config(data_dir)
    return client.post(
        "/app/v0/rpc/createTrainTask",
        json={"projectKey": "demo", "modelName": name, "configYaml": config, **extra},
    )


def test_pose_model_on_a_detector_gets_cropzoom_yaml(client: TestClient, register_project):
    """The pose model folder names the detector and its box setting; the model list shows them."""
    data_dir = single_view_project(register_project)
    make_model(data_dir, "det")

    res = create(
        client,
        data_dir,
        "pose",
        cropzoom={"detector": "det", "crop_ratio": 2.5, "anchor_keypoints": ["l_paw", "r_paw"]},
    )
    assert res.status_code == 200, res.text

    cz = yaml.safe_load((data_dir / "models" / "pose" / "cropzoom.yaml").read_text())
    assert cz == {
        "detector": "det",
        "crop_ratio": 2.5,
        "crop_size": None,
        "anchor_keypoints": ["l_paw", "r_paw"],
        "detector_confidence_thresh": None,
    }

    models = client.post("/app/v0/rpc/listModels", json={"projectKey": "demo"}).json()["models"]
    pose = next(m for m in models if m["model_name"] == "pose")
    assert pose["cropzoom_config"]["detector"] == "det"
    det = next(m for m in models if m["model_name"] == "det")
    assert det["cropzoom_config"] is None


def test_detector_may_still_be_training(client: TestClient, register_project):
    """A pose model can be queued behind a detector that has not finished."""
    data_dir = single_view_project(register_project)
    make_model(data_dir, "det", status="TRAINING")
    res = create(client, data_dir, "pose", cropzoom={"detector": "det", "crop_size": 256})
    assert res.status_code == 200, res.text


def test_refuses_pose_models_crop_and_zoom_cannot_run(client: TestClient, register_project):
    """Missing, context, or failed detectors, and context or semi-supervised pose models, are refused."""
    data_dir = single_view_project(register_project)
    make_model(data_dir, "ctx_det", model_type="heatmap_mhcrnn")
    make_model(data_dir, "failed_det", status="FAILED")
    make_model(data_dir, "det")

    cases = [
        ({"detector": "nope", "crop_ratio": 2.0}, None),
        ({"detector": "ctx_det", "crop_ratio": 2.0}, None),
        ({"detector": "failed_det", "crop_ratio": 2.0}, None),
        ({"detector": "../det", "crop_ratio": 2.0}, None),
        ({"detector": "det", "crop_ratio": 2.0}, model_config(data_dir, model_type="heatmap_mhcrnn")),
        ({"detector": "det", "crop_ratio": 2.0}, model_config(data_dir, losses=["temporal"])),
        ({"detector": "det", "crop_ratio": 1.0}, None),
        ({"detector": "det", "crop_ratio": 2.0, "crop_size": 128}, None),
        ({"detector": "det", "crop_ratio": 2.0, "anchor_keypoints": ["tail"]}, None),
        ({"detector": "det", "crop_ratio": 2.0, "detector_confidence_thresh": 1.0}, None),
        ({"detector": "det", "crop_ratio": 2.0, "detector_confidence_thresh": -0.1}, None),
    ]
    for i, (cropzoom, config) in enumerate(cases):
        res = create(client, data_dir, f"pose{i}", cropzoom=cropzoom, config=config)
        assert res.status_code in (400, 422), (cropzoom, res.text)
        assert not (data_dir / "models" / f"pose{i}").exists(), cropzoom


def test_a_detector_with_a_pose_model_on_it_and_a_cropzoom_model_cannot_be_detectors(
    client: TestClient, register_project
):
    """A crop-and-zoom pose model is not a detector."""
    data_dir = single_view_project(register_project)
    make_model(data_dir, "det")
    assert create(client, data_dir, "pose", cropzoom={"detector": "det", "crop_ratio": 2.0}).status_code == 200
    (data_dir / "models" / "pose" / "train_status.json").write_text('{"status": "COMPLETED"}')
    res = create(client, data_dir, "pose2", cropzoom={"detector": "pose", "crop_ratio": 2.0})
    assert res.status_code == 400, res.text


def test_detector_trained_outside_the_app_needs_a_checkpoint(client: TestClient, register_project):
    """No train_status.json (copied in, trained with the CLI): usable with a checkpoint, refused without."""
    data_dir = single_view_project(register_project)
    det = make_model(data_dir, "det")
    (det / "train_status.json").unlink()

    res = create(client, data_dir, "pose", cropzoom={"detector": "det", "crop_ratio": 2.0})
    assert res.status_code == 400
    assert "no checkpoint" in res.json()["detail"]

    (det / "tb_logs" / "version_0" / "checkpoints").mkdir(parents=True)
    (det / "tb_logs" / "version_0" / "checkpoints" / "last.ckpt").write_bytes(b"")
    res = create(client, data_dir, "pose", cropzoom={"detector": "det", "crop_ratio": 2.0})
    assert res.status_code == 200, res.text

    listed = {m["model_relative_path"]: m for m in client.post(
        "/app/v0/rpc/listModels", json={"projectKey": "demo"}
    ).json()["models"]}
    assert listed["det"]["has_checkpoint"] is True


def test_one_box_setting_per_detector(client: TestClient, register_project):
    """A second pose model on a detector must use the first one's box setting (LP writes the crops into the detector)."""
    data_dir = single_view_project(register_project)
    make_model(data_dir, "det")
    first = {"detector": "det", "crop_ratio": 2.0, "anchor_keypoints": ["l_paw", "r_paw"]}
    assert create(client, data_dir, "pose1", cropzoom=first).status_code == 200

    other_ratio = create(client, data_dir, "pose2", cropzoom={**first, "crop_ratio": 3.0})
    assert other_ratio.status_code == 409, other_ratio.text
    other_anchors = create(client, data_dir, "pose3", cropzoom={**first, "anchor_keypoints": []})
    assert other_anchors.status_code == 409, other_anchors.text
    # The confidence threshold picks the anchors of each box, so it is part of the setting.
    other_thresh = create(client, data_dir, "pose5", cropzoom={**first, "detector_confidence_thresh": 0.5})
    assert other_thresh.status_code == 409, other_thresh.text

    same = create(client, data_dir, "pose4", cropzoom=first)
    assert same.status_code == 200, same.text


def test_multiview_projects_have_no_crop_and_zoom(client: TestClient, register_project):
    data_dir = register_project("demo", views=["camA", "camB"], keypoints=KEYPOINTS)
    make_model(data_dir, "det")
    res = create(client, data_dir, "pose", cropzoom={"detector": "det", "crop_ratio": 2.0})
    assert res.status_code == 400, res.text
    res = create(client, data_dir, "det2", detectorKeypoints=["l_paw", "r_paw"])
    assert res.status_code == 400, res.text


def test_detector_on_a_subset_of_keypoints(client: TestClient, register_project):
    """LPA writes the detector's own label file, with only the chosen keypoints, inside its folder."""
    data_dir = single_view_project(register_project)
    res = create(client, data_dir, "det", detectorKeypoints=["l_paw", "tailbase"])
    assert res.status_code == 200, res.text

    det = data_dir / "models" / "det"
    assert yaml.safe_load((det / "detector.yaml").read_text()) == {
        "keypoints": ["l_paw", "tailbase"],
        "label_file": "CollectedData.csv",
    }
    labels = pd.read_csv(det / DETECTOR_LABELS, header=[0, 1, 2], index_col=0)
    assert list(dict.fromkeys(labels.columns.get_level_values(1))) == ["l_paw", "tailbase"]
    assert labels.loc["labeled-data/s1/img1.png"].tolist() == [13, 14, 17, 18]

    config = yaml.safe_load((det / "config.yaml").read_text())
    assert config["data"]["csv_file"] == str(det / DETECTOR_LABELS)
    assert config["data"]["keypoint_names"] == ["l_paw", "tailbase"]
    assert config["data"]["num_keypoints"] == 2
    assert config["data"]["columns_for_singleview_pca"] == [0, 1]
    # The project label file is unchanged.
    project_labels = pd.read_csv(data_dir / "CollectedData.csv", header=[0, 1, 2], index_col=0)
    assert project_labels.shape == (2, 8)


def test_detector_keypoints_must_be_project_keypoints(client: TestClient, register_project):
    data_dir = single_view_project(register_project)
    for keypoints in (["tail"], ["nose"], []):
        res = create(client, data_dir, "det", detectorKeypoints=keypoints)
        assert res.status_code == 400, (keypoints, res.text)
        assert not (data_dir / "models" / "det").exists()


def test_renaming_a_detector_updates_its_pose_models(client: TestClient, register_project):
    """cropzoom.yaml names the detector, and a trained pose model's config points into its folder."""
    data_dir = single_view_project(register_project)
    det = make_model(data_dir, "det")
    assert create(client, data_dir, "pose", cropzoom={"detector": "det", "crop_ratio": 2.0}).status_code == 200
    pose = data_dir / "models" / "pose"
    # What litpose train --detector_model saves.
    config = yaml.safe_load((pose / "config.yaml").read_text())
    config["data"]["data_dir"] = str(det / "cropped_images")
    config["data"]["video_dir"] = str(det / "cropped_videos")
    config["data"]["csv_file"] = str(det / "image_preds" / "CollectedData.csv" / "cropped_CollectedData.csv")
    config["eval"] = {"test_videos_directory": str(det / "cropped_videos")}
    (pose / "config.yaml").write_text(yaml.safe_dump(config))

    res = client.post(
        "/app/v0/rpc/renameModel",
        json={"projectKey": "demo", "modelRelativePath": "det", "newModelName": "det_v2"},
    )
    assert res.status_code == 200, res.text

    new_det = data_dir / "models" / "det_v2"
    assert yaml.safe_load((pose / "cropzoom.yaml").read_text())["detector"] == "det_v2"
    config = yaml.safe_load((pose / "config.yaml").read_text())
    assert config["data"]["data_dir"] == str(new_det / "cropped_images")
    assert config["data"]["video_dir"] == str(new_det / "cropped_videos")
    assert config["data"]["csv_file"] == str(
        new_det / "image_preds" / "CollectedData.csv" / "cropped_CollectedData.csv"
    )
    assert config["eval"]["test_videos_directory"] == str(new_det / "cropped_videos")


def test_renaming_a_detector_leaves_an_untrained_pose_model_on_the_project_labels(
    client: TestClient, register_project
):
    """Only a trained pose model points into the detector's crops; one still PENDING trains from the
    project label file, however its data_dir is spelled (here with a trailing slash)."""
    data_dir = single_view_project(register_project)
    make_model(data_dir, "det")
    assert create(client, data_dir, "pose", cropzoom={"detector": "det", "crop_ratio": 2.0}).status_code == 200
    pose = data_dir / "models" / "pose"
    config = yaml.safe_load((pose / "config.yaml").read_text())
    config["data"]["data_dir"] = str(data_dir) + "/"
    (pose / "config.yaml").write_text(yaml.safe_dump(config))
    before = (pose / "config.yaml").read_text()

    res = client.post(
        "/app/v0/rpc/renameModel",
        json={"projectKey": "demo", "modelRelativePath": "det", "newModelName": "det_v2"},
    )
    assert res.status_code == 200, res.text

    assert yaml.safe_load((pose / "cropzoom.yaml").read_text())["detector"] == "det_v2"
    assert (pose / "config.yaml").read_text() == before


def test_renaming_an_eks_member_updates_ensemble_yaml(client: TestClient, register_project):
    data_dir = single_view_project(register_project)
    make_model(data_dir, "m1")
    make_model(data_dir, "m2")
    res = client.post(
        "/app/v0/rpc/createEksModel",
        json={
            "projectKey": "demo",
            "modelName": "eks",
            "members": [{"id": "m1"}, {"id": "m2"}],
            "view_names": [],
        },
    )
    assert res.status_code == 200, res.text
    res = client.post(
        "/app/v0/rpc/renameModel",
        json={"projectKey": "demo", "modelRelativePath": "m1", "newModelName": "m1_new"},
    )
    assert res.status_code == 200, res.text
    ens = yaml.safe_load((data_dir / "models" / "eks" / "ensemble.yaml").read_text())
    assert ens["members"] == [{"id": "m1_new"}, {"id": "m2"}]


def test_renaming_a_subset_detector_updates_its_own_label_file_path(client: TestClient, register_project):
    """Its config names its label file (and maybe more) inside its own folder; those move with it."""
    data_dir = single_view_project(register_project)
    res = create(client, data_dir, "det", detectorKeypoints=["l_paw", "tailbase"])
    assert res.status_code == 200, res.text
    det = data_dir / "models" / "det"
    config = yaml.safe_load((det / "config.yaml").read_text())
    assert config["data"]["csv_file"] == str(det / DETECTOR_LABELS)
    config.setdefault("eval", {})["saved_vid_preds_dir"] = str(det / "video_preds")
    config["eval"]["elsewhere"] = str(data_dir / "videos")
    (det / "config.yaml").write_text(yaml.safe_dump(config))

    res = client.post(
        "/app/v0/rpc/renameModel",
        json={"projectKey": "demo", "modelRelativePath": "det", "newModelName": "det_v2"},
    )
    assert res.status_code == 200, res.text

    new_det = data_dir / "models" / "det_v2"
    config = yaml.safe_load((new_det / "config.yaml").read_text())
    assert config["data"]["csv_file"] == str(new_det / DETECTOR_LABELS)
    assert config["eval"]["saved_vid_preds_dir"] == str(new_det / "video_preds")
    assert config["eval"]["elsewhere"] == str(data_dir / "videos")


def test_detector_confidence_per_keypoint_for_the_anchor_warning(client: TestClient, register_project):
    """The dialog warns about an anchor the detector is unsure of, from LP's predictions on the labeled frames."""
    data_dir = single_view_project(register_project)
    det = make_model(data_dir, "det")

    def confidence(path="det"):
        res = client.post(
            "/app/v0/rpc/getDetectorConfidence", json={"projectKey": "demo", "modelRelativePath": path}
        )
        assert res.status_code == 200, res.text
        return res.json()["mean_confidence"]

    assert confidence() is None  # not trained yet: no predictions.csv
    columns = pd.MultiIndex.from_tuples(
        [("heatmap_tracker", kp, c) for kp in ("nose", "tailtip") for c in ("x", "y", "likelihood")]
    )
    pd.DataFrame(
        [[1, 2, 0.9, 3, 4, 0.0], [1, 2, 0.7, 3, 4, 0.1]], index=["a.png", "b.png"], columns=columns
    ).to_csv(det / "predictions.csv")

    assert confidence() == {"nose": pytest.approx(0.8), "tailtip": pytest.approx(0.05)}
    res = client.post(
        "/app/v0/rpc/getDetectorConfidence", json={"projectKey": "demo", "modelRelativePath": "../.."}
    )
    assert res.status_code == 400


def test_suggested_crop_size_from_the_labels_then_from_the_detector(client: TestClient, register_project, fake_lp):
    """Fixed size suggested from the labeled frames, with box centres from LP's box stage (here
    the stand-in, which centres on the anchors' mean): every labeled keypoint inside."""
    data_dir = single_view_project(register_project)  # 2 frames; keypoints (1,2) (3,4) (5,6) (7,8), +10 in img1
    det = make_model(data_dir, "det", status="TRAINING")

    def suggest(**extra):
        res = client.post(
            "/app/v0/rpc/suggestCropSize",
            json={"projectKey": "demo", "detector": "det", "labelFile": "CollectedData.csv", **extra},
        )
        assert res.status_code == 200, res.text
        return res.json()

    # Not trained: centres from the labels. Anchors l_paw (3,4), r_paw (5,6): centre (4,5);
    # the farthest labels, nose (1,2) and tailbase (7,8), are 3 px away in x and y: side 6 -> 32.
    got = suggest(anchorKeypoints=["l_paw", "r_paw"])
    assert got["source"] == "labels"
    assert got["frames"] == 2
    assert got["suggested_crop_size"] == 32
    assert got["coverage"] == {kp: 1.0 for kp in KEYPOINTS}
    # A 4 px box around (4,5) is (2..6, 3..7): only l_paw and r_paw are inside.
    assert suggest(anchorKeypoints=["l_paw", "r_paw"], cropSize=4)["coverage"] == {
        "nose": 0.0, "l_paw": 1.0, "r_paw": 1.0, "tailbase": 0.0,
    }

    # Trained: centres from its predictions on the labeled frames, with the threshold handed to LP.
    (det / "train_status.json").write_text('{"status": "COMPLETED"}')
    columns = pd.MultiIndex.from_tuples(
        [("heatmap_tracker", kp, c) for kp in KEYPOINTS for c in ("x", "y", "likelihood")]
    )
    rows = [
        [1, 2, 0.9, 103, 104, 0.1, 5, 6, 0.9, 7, 8, 0.9],  # l_paw way off, but unsure: left out
        [11, 12, 0.9, 13, 14, 0.9, 15, 16, 0.9, 17, 18, 0.9],
    ]
    pd.DataFrame(rows, index=["labeled-data/s1/img0.png", "labeled-data/s1/img1.png"], columns=columns).to_csv(
        det / "predictions.csv"
    )
    fake_lp.unlink()
    got = suggest(confidenceThresh=0.3)
    assert got["source"] == "detector"
    calls = [json.loads(line) for line in fake_lp.read_text().splitlines()]
    assert {c["confidence_thresh"] for c in calls} == {0.3}
    assert [round(c, 6) for row in calls[0]["confidence"] for c in row] == [0.9, 0.1, 0.9, 0.9] + [0.9] * 4


def test_model_list_shows_the_coverage_gate(client: TestClient, register_project):
    data_dir = single_view_project(register_project)
    make_model(data_dir, "det")
    assert create(client, data_dir, "pose", cropzoom={"detector": "det", "crop_size": 256}).status_code == 200
    (data_dir / "models" / "pose" / "cropzoom_coverage.json").write_text(
        json.dumps({"coverage": {"nose": 0.5, "tailbase": 1.0}, "low": ["nose"], "min": 0.95})
    )
    models = client.post("/app/v0/rpc/listModels", json={"projectKey": "demo"}).json()["models"]
    pose = next(m for m in models if m["model_name"] == "pose")
    assert pose["cropzoom_coverage"]["low"] == ["nose"]
    assert next(m for m in models if m["model_name"] == "det")["cropzoom_coverage"] is None
