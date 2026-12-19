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


def _chain(tmp_path: Path, monkeypatch, predict_exit: int = 0, first_row=(100, 100, 120, 100, 110, 140),
           during_predict=None, before_run=None):
    """Run the chain with LP faked: predict writes predictions where LP would (honouring
    ``--output-dir``), crop writes a cropped CSV from the rows it is given, LP's box stage is
    stubbed. ``during_predict`` runs while predict is "running" (a Labeler save, for example);
    ``before_run(det)`` runs once the models exist."""
    _labels(tmp_path, {
        "labeled-data/a.png": list(first_row),
        "labeled-data/b.png": [300, 300, 320, 300, 310, 390],  # tail outside a 128 box
    })
    det = model(tmp_path, "det")
    pose = model(tmp_path, "pose", status="PREPARING_CROPS", cropzoom={**CZ, "crop_size": 128})
    if before_run:
        before_run(det)
    calls: list[list[str]] = []

    def arg(cmd, flag):
        return Path(cmd[cmd.index(flag) + 1]) if flag in cmd else None

    def call(cmd, **kw):
        calls.append(cmd)
        csv = Path(cmd[3])
        if cmd[1] == "predict":
            out = arg(cmd, "--output-dir") or det
            preds_dir = out / "image_preds" / csv.name
            preds_dir.mkdir(parents=True, exist_ok=True)
            text = csv.read_text().splitlines()
            text[0] += ",me" * 3
            text[1] += ",nose,ear,tail"
            text[2] += ",likelihood" * 3
            # LP's predictions put likelihood after each x, y; order doesn't matter to the chain.
            rows = [r + ",0.9,0.2,0.9" for r in text[3:]]
            (preds_dir / "predictions.csv").write_text("\n".join(text[:3] + rows) + "\n")
            if during_predict:
                during_predict()
            return predict_exit
        if cmd[1] == "crop":
            bbox_dir = arg(cmd, "--bbox_dir") or det / "image_preds" / csv.name
            assert (bbox_dir / "bbox.csv").exists()
            out = det / "image_preds" / csv.name
            out.mkdir(parents=True, exist_ok=True)
            (out / f"cropped_{csv.name}").write_text(csv.read_text())
        return 0

    stage_args = {}

    def boxes(xy, confidence, keypoints, cz, hw):
        stage_args.update(keypoints=keypoints, confidence=confidence[0].tolist(), hw=hw, cz=cz)
        return np.array([[46, 56, 128, 128], [246, 256, 128, 128]])

    monkeypatch.setattr(cropzoom_train.subprocess, "call", call)
    # The command as found on PATH or beside this Python: plain "litpose" here.
    monkeypatch.setattr(cropzoom_train, "litpose_executable", lambda: "litpose")
    monkeypatch.setattr(lp_boxes, "training_boxes", boxes)
    ret = cropzoom_train.run(pose, det)
    return ret, calls, pose, det, stage_args


def test_chain_predicts_boxes_crops_then_trains(tmp_path, monkeypatch, capsys):
    ret, calls, pose, det, stage = _chain(tmp_path, monkeypatch)
    work = pose / "detector_preds"
    snapshot = work / "CollectedData.csv"
    assert ret == 0
    assert calls == [
        ["litpose", "predict", str(det), str(snapshot), "--output-dir", str(work), "--overwrite", "--skip_viz"],
        ["litpose", "crop", str(det), str(snapshot), "--bbox_dir", str(work / "image_preds" / "CollectedData.csv")],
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
    bbox = (work / "image_preds" / "CollectedData.csv" / "bbox.csv").read_text().splitlines()
    assert bbox == [",x,y,h,w", "labeled-data/a.png,46,56,128,128", "labeled-data/b.png,246,256,128,128"]
    out = capsys.readouterr().out
    assert "tail: 50.0% of labels inside the training crops" in out
    assert "nose: 100.0%" in out


def test_frame_labeled_during_the_chain_does_not_reach_the_crops(tmp_path, monkeypatch):
    """The chain reads the label file once: a row saved while the detector predicts would
    have no box and train with NaN labels."""
    live = tmp_path / "CollectedData.csv"

    def label_a_new_frame():
        live.write_text(live.read_text() + "labeled-data/c.png,1,1,2,2,3,3\n")

    ret, calls, pose, det, _ = _chain(tmp_path, monkeypatch, during_predict=label_a_new_frame)
    assert ret == 0
    cropped = (det / "image_preds" / "CollectedData.csv" / "cropped_CollectedData.csv").read_text()
    assert "labeled-data/b.png" in cropped
    assert "labeled-data/c.png" not in cropped
    assert "labeled-data/c.png" in live.read_text()  # the live file is left alone


def test_chain_leaves_the_detectors_own_predictions_alone(tmp_path, monkeypatch):
    """LP wrote the detector's image_preds/<csv>/predictions.csv (with its train/val/test split)
    after training; the chain predicts into the pose model's folder instead."""
    det_preds = tmp_path / "models" / "det" / "image_preds" / "CollectedData.csv"

    def lp_evaluated(det):
        det_preds.mkdir(parents=True)
        (det_preds / "predictions.csv").write_text("LP's evaluation\n")
        (det_preds / "predictions_pixel_error.csv").write_text("LP's metrics\n")

    ret, *_ = _chain(tmp_path, monkeypatch, before_run=lp_evaluated)
    assert ret == 0
    assert (det_preds / "predictions.csv").read_text() == "LP's evaluation\n"
    assert (det_preds / "predictions_pixel_error.csv").read_text() == "LP's metrics\n"
    assert not (det_preds / "bbox.csv").exists()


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



def test_predict_usage_error_says_lp_2_5_is_needed(tmp_path, monkeypatch):
    """LP 2.4.4 has no ``predict --output-dir``: argparse exits 2. Other failures don't say so."""
    *_, pose, _, _ = _chain(tmp_path, monkeypatch, predict_exit=2)
    assert "Lightning Pose 2.5.0" in _status(pose)["error"]


def test_other_predict_failures_do_not_blame_the_lp_version(tmp_path, monkeypatch):
    *_, pose, _, _ = _chain(tmp_path, monkeypatch, predict_exit=1)
    assert "2.5.0" not in _status(pose)["error"]
