"""Crop and zoom training: the scheduler waits for the detector, then runs the chain."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

from litpose_app import lp_boxes, train_scheduler
from litpose_app.tasks import cropzoom_train
from tests.routes.test_cropzoom import CZ, KEYPOINTS, _labels, model


def _status(d: Path) -> dict:
    return json.loads((d / "train_status.json").read_text())


@pytest.mark.parametrize(
    "det_status, launched, pose_status",
    [
        ("TRAINING", False, "PENDING"),
        ("COMPLETED", True, "PENDING"),
        ("FAILED", False, "FAILED"),
        (None, False, "FAILED"),  # detector deleted
    ],
)
def test_pose_model_waits_for_its_detector(tmp_path, det_status, launched, pose_status):
    if det_status:
        model(tmp_path, "det", status=det_status)
    pose = model(tmp_path, "pose", status="PENDING", cropzoom=CZ)
    base = tmp_path / "models"
    assert (train_scheduler._next_launchable(base) == pose) is launched
    assert _status(pose)["status"] == pose_status
    if pose_status == "FAILED":
        assert "det" in _status(pose)["error"]
        assert "Detector model 'det'" in (pose / "train_stderr.log").read_text()


def test_scheduler_launches_the_chain(tmp_path, monkeypatch):
    model(tmp_path, "det")
    pose = model(tmp_path, "pose", status="PENDING", cropzoom=CZ)
    launched = []

    class Proc:
        pid = 4242

        def __init__(self, cmd, **kw):
            launched.append(cmd)

    monkeypatch.setattr(train_scheduler.subprocess, "Popen", Proc)
    train_scheduler._launch_training(pose, tmp_path / "models")
    assert launched == [
        [sys.executable, "-m", "litpose_app.tasks.cropzoom_train", str(pose), str(tmp_path / "models" / "det")]
    ]
    assert _status(pose) == {"status": "PREPARING_CROPS", "pid": 4242, "progress": None, "error": None}


def _chain(tmp_path: Path, monkeypatch, predict_exit: int = 0, first_row=(100, 100, 120, 100, 110, 140)):
    """Run the chain with LP faked: predict writes predictions, LP's box stage is stubbed."""
    _labels(tmp_path, {
        "labeled-data/a.png": list(first_row),
        "labeled-data/b.png": [300, 300, 320, 300, 310, 390],  # tail outside a 128 box
    })
    det = model(tmp_path, "det")
    pose = model(tmp_path, "pose", status="PREPARING_CROPS", cropzoom={**CZ, "crop_size": 128})
    preds_dir = det / "image_preds" / "CollectedData.csv"
    calls: list[list[str]] = []

    def call(cmd, **kw):
        calls.append(cmd)
        if cmd[1] == "predict":
            preds_dir.mkdir(parents=True)
            text = (tmp_path / "CollectedData.csv").read_text().splitlines()
            text[0] += ",me" * 3
            text[1] += ",nose,ear,tail"
            text[2] += ",likelihood" * 3
            # LP's predictions put likelihood after each x, y; order doesn't matter to the chain.
            rows = [r + ",0.9,0.2,0.9" for r in text[3:]]
            (preds_dir / "predictions.csv").write_text("\n".join(text[:3] + rows) + "\n")
            return predict_exit
        return 0

    stage_args = {}

    def boxes(xy, confidence, keypoints, cz, hw):
        stage_args.update(keypoints=keypoints, confidence=confidence[0].tolist(), hw=hw, cz=cz)
        return np.array([[46, 56, 128, 128], [246, 256, 128, 128]])

    monkeypatch.setattr(cropzoom_train.subprocess, "call", call)
    monkeypatch.setattr(lp_boxes, "training_boxes", boxes)
    ret = cropzoom_train.run(pose, det)
    return ret, calls, pose, det, stage_args


def test_chain_predicts_boxes_crops_then_trains(tmp_path, monkeypatch, capsys):
    ret, calls, pose, det, stage = _chain(tmp_path, monkeypatch)
    csv = str(tmp_path / "CollectedData.csv")
    assert ret == 0
    assert calls == [
        ["litpose", "predict", str(det), csv, "--overwrite", "--skip_viz"],
        ["litpose", "crop", str(det), csv],
        [
            "litpose", "train", str(pose / "config.yaml"), "--output_dir", str(pose),
            "--detector_model", str(det), "--overrides", "eval.predict_vids_after_training=false",
        ],
    ]
    # LP's stage gets the detector's keypoints and confidences, the frame size and the setting.
    assert stage["keypoints"] == KEYPOINTS
    assert stage["confidence"] == [0.9, 0.2, 0.9]
    assert stage["hw"] == (400, 600)
    assert stage["cz"].detector_confidence_thresh == 0.5
    bbox = (det / "image_preds" / "CollectedData.csv" / "bbox.csv").read_text().splitlines()
    assert bbox == [",x,y,h,w", "labeled-data/a.png,46,56,128,128", "labeled-data/b.png,246,256,128,128"]
    out = capsys.readouterr().out
    assert "tail: 50.0% of labels inside the training crops" in out
    assert "nose: 100.0%" in out


def test_chain_keeps_an_unlabeled_first_frame(tmp_path, monkeypatch):
    # pandas reads an all-empty first row as the index name; LP keeps the row.
    ret, calls, *_ = _chain(tmp_path, monkeypatch, first_row=[float("nan")] * 6)
    assert ret == 0
    assert [c[1] for c in calls] == ["predict", "crop", "train"]


def test_each_labeled_frame_gets_its_own_box():
    """Labeled frames aren't consecutive: one with too few confident anchors doesn't take the
    previous image's box. Runs LP's real stage; skipped where LP isn't installed (CI)."""
    pytest.importorskip("lightning_pose")
    from litpose_app.cropzoom import CropZoomConfig

    xy = np.array([[[100, 100], [120, 100], [110, 140]], [[300, 300], [320, 300], [310, 340]]], float)
    confidence = np.array([[0.9, 0.9, 0.9], [0.9, 0.2, 0.9]])  # frame 2: one confident anchor
    cz = CropZoomConfig(detector="det", crop_size=128, anchor_keypoints=["nose", "ear"])
    boxes = lp_boxes.training_boxes(xy, confidence, KEYPOINTS, cz, (400, 600))
    assert boxes[1].tolist() != boxes[0].tolist()


def test_chain_failure_fails_the_model(tmp_path, monkeypatch):
    ret, calls, pose, *_ = _chain(tmp_path, monkeypatch, predict_exit=1)
    assert ret == 1
    assert [c[1] for c in calls] == ["predict"]
    assert _status(pose)["status"] == "FAILED"
    assert "litpose predict" in _status(pose)["error"]

