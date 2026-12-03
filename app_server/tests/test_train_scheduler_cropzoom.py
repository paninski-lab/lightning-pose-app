"""The train scheduler runs a crop-and-zoom pose model's chain: crops from the detector, then train.

A fake ``litpose`` on PATH records each call (and the model's status at that moment) and
writes what LP would: the detector's predictions on a label file after ``predict`` (the
labels, with confidence from FAKE_LIKELIHOOD), COMPLETED in train_status.json after ``train``.
The chain's call to LP's box stage goes to the stand-in in fake_lp/ (put first on the chain's
PYTHONPATH), which logs how it was called; LP's own rule is tested against the real LP in
test_cropzoom_boxes.py.
"""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import cv2
import numpy as np
import pandas as pd
import pytest
import yaml

from litpose_app import train_scheduler
from litpose_app.cropzoom import (
    DETECTOR_LABELS,
    CropZoomConfig,
    DetectorConfig,
    write_cropzoom,
    write_detector,
)

KEYPOINTS = ["nose", "l_paw", "r_paw", "tailbase"]

FAKE_LITPOSE = """#!{python}
import json, os, sys
from pathlib import Path
try:
    status = json.loads(Path("train_status.json").read_text()).get("status")
except Exception:
    status = None
with open(os.environ["FAKE_LITPOSE_LOG"], "a") as f:
    f.write(json.dumps({{"argv": sys.argv[1:], "cwd": os.getcwd(), "status": status}}) + "\\n")
if os.environ.get("FAKE_LITPOSE_FAIL") == sys.argv[1]:
    print("fake failure", file=sys.stderr)
    sys.exit(1)
if sys.argv[1] == "predict" and sys.argv[3].endswith(".csv"):
    import pandas as pd
    labels = pd.read_csv(sys.argv[3], header=[0, 1, 2], index_col=0)
    lik = json.loads(os.environ.get("FAKE_LIKELIHOOD", "{{}}"))
    out = {{}}
    for kp in dict.fromkeys(labels.columns.get_level_values(1)):
        for c in ("x", "y"):
            out[("heatmap_tracker", kp, c)] = labels[(labels.columns[0][0], kp, c)].to_numpy()
        out[("heatmap_tracker", kp, "likelihood")] = [lik.get(kp, 0.9)] * len(labels)
    preds = pd.DataFrame(out, index=labels.index)
    preds.columns.names = ["scorer", "bodyparts", "coords"]
    preds_dir = Path(sys.argv[2]) / "image_preds" / Path(sys.argv[3]).name
    preds_dir.mkdir(parents=True, exist_ok=True)
    preds.to_csv(preds_dir / "predictions.csv")
if sys.argv[1] == "train":
    import shutil, yaml
    out_dir = Path(sys.argv[sys.argv.index("--output_dir") + 1])
    # As LP does: copy the training label file into the model folder, by name.
    if "--detector_model" not in sys.argv:
        data = yaml.safe_load(Path(sys.argv[2]).read_text())["data"]
        src = Path(data["csv_file"])
        if not src.is_absolute():
            src = Path(data["data_dir"]) / src
        shutil.copyfile(src, out_dir / src.name)
    out = out_dir / "train_status.json"
    data = json.loads(out.read_text())
    data["status"] = "COMPLETED"
    out.write_text(json.dumps(data))
"""


@pytest.fixture()
def fake_litpose(tmp_path, monkeypatch) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    exe = bin_dir / "litpose"
    exe.write_text(FAKE_LITPOSE.format(python=sys.executable))
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    log = tmp_path / "litpose_calls.jsonl"
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_LITPOSE_LOG", str(log))
    # The chain runs as `python -m litpose_app...`; make this checkout importable there, with
    # the stand-in for LP's box stage ahead of any installed LP.
    src = str(Path(train_scheduler.__file__).parents[1])
    fake_lp = str(Path(__file__).parent / "fake_lp")
    monkeypatch.setenv(
        "PYTHONPATH", os.pathsep.join(filter(None, [fake_lp, src, os.environ.get("PYTHONPATH")]))
    )
    monkeypatch.setenv("FAKE_LP_STAGE_LOG", str(tmp_path / "fake_lp_stage.jsonl"))
    return log


def stage_calls(log: Path) -> list[dict]:
    """How the chain called LP's box stage (the stand-in's log, beside the litpose log)."""
    path = log.parent / "fake_lp_stage.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def calls(log: Path) -> list[dict]:
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text().splitlines()]


def write_labels(path: Path, keypoints: list[str], images: list[str]) -> None:
    columns = pd.MultiIndex.from_tuples(
        [("scorer", kp, c) for kp in keypoints for c in ("x", "y")],
        names=["scorer", "bodyparts", "coords"],
    )
    rows = [[float(i + j) for j in range(2 * len(keypoints))] for i in range(len(images))]
    pd.DataFrame(rows, index=images, columns=columns).to_csv(path)


@pytest.fixture()
def project(tmp_path) -> tuple[Path, Path]:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    write_labels(data_dir / "CollectedData.csv", KEYPOINTS, ["labeled-data/a.png", "labeled-data/b.png"])
    # The labeled frames, 40 x 60: LP's box stage takes the frame size.
    (data_dir / "labeled-data").mkdir()
    for name in ("a.png", "b.png"):
        cv2.imwrite(str(data_dir / "labeled-data" / name), np.zeros((40, 60, 3), np.uint8))
    model_base = data_dir / "models"
    model_base.mkdir()
    return data_dir, model_base


def make_model(model_base: Path, data_dir: Path, name: str, status: str, keypoints=KEYPOINTS, csv="CollectedData.csv") -> Path:
    d = model_base / name
    d.mkdir()
    (d / "config.yaml").write_text(
        yaml.safe_dump(
            {
                "data": {"data_dir": str(data_dir), "csv_file": csv, "keypoint_names": keypoints},
                "model": {"model_type": "heatmap", "losses_to_use": []},
            }
        )
    )
    (d / "train_status.json").write_text(json.dumps({"status": status}))
    (d / "train_stdout.log").touch()
    (d / "train_stderr.log").touch()
    return d


def make_pose(model_base: Path, data_dir: Path, name: str = "pose", detector: str = "det", **box) -> Path:
    d = make_model(model_base, data_dir, name, "PENDING")
    write_cropzoom(d, CropZoomConfig(detector=detector, **(box or {"crop_ratio": 2.0})))
    return d


def status_of(d: Path) -> dict:
    return json.loads((d / "train_status.json").read_text())


def run_to_end(model_dir: Path, model_base: Path) -> int:
    proc = train_scheduler._launch_training(model_dir, model_base)
    return proc.wait(timeout=60)


def test_chain_makes_crops_from_the_detector_then_trains(project, fake_litpose):
    data_dir, model_base = project
    det = make_model(model_base, data_dir, "det", "COMPLETED")
    pose = make_pose(model_base, data_dir, crop_ratio=2.5, anchor_keypoints=["l_paw", "r_paw"])

    assert run_to_end(pose, model_base) == 0

    labels = str(data_dir / "CollectedData.csv")
    assert [c["argv"] for c in calls(fake_litpose)] == [
        ["predict", str(det), labels, "--overwrite", "--skip_viz"],
        ["crop", str(det), labels, "--bbox_dir", str(det / "image_preds" / "CollectedData.csv")],
        [
            "train", str(pose / "config.yaml"), "--output_dir", str(pose),
            "--detector_model", str(det), "--overrides", "eval.predict_vids_after_training=false",
        ],
    ]
    # The crop steps show as their own status; LP's train takes over from there.
    assert [c["status"] for c in calls(fake_litpose)][:2] == ["PREPARING_CROPS"] * 2
    assert status_of(pose)["status"] == "COMPLETED"
    assert "litpose crop" in (pose / "train_stdout.log").read_text()
    # LPA wrote the boxes litpose crop reads, from the anchors l_paw (2+i, 3+i), r_paw (4+i, 5+i):
    # centre (3+i, 4+i), side ceil(2 * 2.5) + 1 = 6.
    boxes = pd.read_csv(det / "image_preds" / "CollectedData.csv" / "bbox.csv", index_col=0)
    assert boxes.to_dict("split") == {
        "index": ["labeled-data/a.png", "labeled-data/b.png"],
        "columns": ["x", "y", "h", "w"],
        "data": [[0, 1, 6, 6], [1, 2, 6, 6]],
    }


def test_coverage_gate_logs_each_keypoint_and_warns_without_failing(project, fake_litpose):
    """Labels outside their training crop: logged per keypoint, saved for the Models page; the model still trains."""
    data_dir, model_base = project
    make_model(model_base, data_dir, "det", "COMPLETED")
    # Boxes from l_paw (2+i, 3+i) and r_paw (4+i, 5+i): side 6 at (i, 1+i), so tailbase (6+i, 7+i) is just outside.
    pose = make_pose(model_base, data_dir, crop_ratio=2.5, anchor_keypoints=["l_paw", "r_paw"])
    (pose / "cropzoom_coverage.json").write_text("stale")

    assert run_to_end(pose, model_base) == 0

    assert status_of(pose)["status"] == "COMPLETED"
    log = (pose / "train_stdout.log").read_text()
    assert "[LPA] nose: 100.0% of its labels inside the training crops" in log
    assert "[LPA] tailbase: 0.0% of its labels inside the training crops" in log
    assert "of the labels of tailbase are inside the training crops" in log
    saved = json.loads((pose / "cropzoom_coverage.json").read_text())
    assert saved["low"] == ["tailbase"]
    assert saved["coverage"]["l_paw"] == 1.0


def test_subset_detector_gets_its_label_file_from_the_pose_label_file(project, fake_litpose):
    """The detector predicts on its own keypoints (LP exits 1 on a label file with more), rewritten so new labels get boxes."""
    data_dir, model_base = project
    det = make_model(model_base, data_dir, "det", "COMPLETED", keypoints=["l_paw", "tailbase"])
    write_detector(det, DetectorConfig(keypoints=["l_paw", "tailbase"], label_file="CollectedData.csv"))
    # Labels added after the detector trained.
    write_labels(
        data_dir / "CollectedData.csv", KEYPOINTS,
        ["labeled-data/a.png", "labeled-data/b.png", "labeled-data/new.png"],
    )
    pose = make_pose(model_base, data_dir, crop_size=300)

    assert run_to_end(pose, model_base) == 0

    det_labels = det / DETECTOR_LABELS
    argv = [c["argv"] for c in calls(fake_litpose)]
    assert argv[0] == ["predict", str(det), str(det_labels), "--overwrite", "--skip_viz"]
    assert argv[1] == [
        "crop", str(det), str(data_dir / "CollectedData.csv"),
        "--bbox_dir", str(det / "image_preds" / Path(DETECTOR_LABELS).name),
    ]
    df = pd.read_csv(det_labels, header=[0, 1, 2], index_col=0)
    assert list(df.index) == ["labeled-data/a.png", "labeled-data/b.png", "labeled-data/new.png"]
    assert list(dict.fromkeys(df.columns.get_level_values(1))) == ["l_paw", "tailbase"]


def test_failed_crop_step_fails_the_model_without_training(project, fake_litpose, monkeypatch):
    data_dir, model_base = project
    make_model(model_base, data_dir, "det", "COMPLETED")
    pose = make_pose(model_base, data_dir)
    monkeypatch.setenv("FAKE_LITPOSE_FAIL", "crop")

    assert run_to_end(pose, model_base) != 0

    assert [c["argv"][0] for c in calls(fake_litpose)] == ["predict", "crop"]
    st = status_of(pose)
    assert st["status"] == "FAILED"
    assert "litpose crop" in st["error"]
    assert "fake failure" in (pose / "train_stderr.log").read_text()


def test_training_boxes_come_from_lps_box_stage_with_the_cropzoom_settings(project, fake_litpose, monkeypatch):
    """The chain hands LP's KeypointBboxStage the cropzoom.yaml settings and the detector's
    predictions with their confidence, and writes the boxes it returns; the log warns about
    an anchor the detector is unsure of."""
    data_dir, model_base = project
    det = make_model(model_base, data_dir, "det", "COMPLETED")
    pose = make_pose(
        model_base, data_dir, crop_size=320, detector_confidence_thresh=0.4,
        anchor_keypoints=["nose", "tailbase"],
    )
    monkeypatch.setenv("FAKE_LIKELIHOOD", json.dumps({"tailbase": 0.02}))

    assert run_to_end(pose, model_base) == 0

    [call] = stage_calls(fake_litpose)
    assert {k: call[k] for k in ("anchor_keypoints", "crop_ratio", "crop_height", "crop_width", "confidence_thresh")} == {
        "anchor_keypoints": ["nose", "tailbase"],
        "crop_ratio": None,
        "crop_height": 320,
        "crop_width": 320,
        "confidence_thresh": 0.4,
    }
    np.testing.assert_allclose(call["confidence"], [[0.9, 0.02], [0.9, 0.02]], rtol=1e-6)
    assert call["frame_hw"] == [40, 60]
    # The stand-in centres its box on the anchors: nose (i, 1+i), tailbase (6+i, 7+i).
    boxes = pd.read_csv(det / "image_preds" / "CollectedData.csv" / "bbox.csv", index_col=0)
    assert boxes.loc["labeled-data/a.png"].tolist() == [3 - 160, 4 - 160, 320, 320]
    assert "mean confidence 0.02 for anchor keypoint tailbase" in (pose / "train_stdout.log").read_text()


def test_subset_detector_label_file_is_rewritten_before_it_trains(project, fake_litpose):
    data_dir, model_base = project
    # As createTrainTask writes it: the config names LPA's label file in the detector folder.
    det = make_model(
        model_base, data_dir, "det", "PENDING", keypoints=["l_paw", "tailbase"],
        csv=str(model_base / "det" / DETECTOR_LABELS),
    )
    write_detector(det, DetectorConfig(keypoints=["l_paw", "tailbase"], label_file="CollectedData.csv"))

    assert run_to_end(det, model_base) == 0

    df = pd.read_csv(det / DETECTOR_LABELS, header=[0, 1, 2], index_col=0)
    assert list(df.index) == ["labeled-data/a.png", "labeled-data/b.png"]
    assert [c["argv"] for c in calls(fake_litpose)] == [
        ["train", str(det / "config.yaml"), "--output_dir", str(det)],
    ]


def test_pose_model_waits_for_its_detector_without_holding_up_others(project):
    data_dir, model_base = project
    make_model(model_base, data_dir, "det", "TRAINING")
    pose = make_pose(model_base, data_dir, name="a_pose")
    other = make_model(model_base, data_dir, "b_other", "PENDING")

    assert train_scheduler._next_launchable(model_base) == other
    assert status_of(pose)["status"] == "PENDING"

    (model_base / "det" / "train_status.json").write_text('{"status": "COMPLETED"}')
    assert train_scheduler._next_launchable(model_base) == pose


@pytest.mark.parametrize("detector_state", ["FAILED", "CANCELED", "deleted"])
def test_pose_model_fails_when_its_detector_cannot_finish(project, detector_state):
    data_dir, model_base = project
    if detector_state != "deleted":
        make_model(model_base, data_dir, "det", detector_state)
    pose = make_pose(model_base, data_dir)

    assert train_scheduler._next_launchable(model_base) is None

    st = status_of(pose)
    assert st["status"] == "FAILED"
    assert "det" in st["error"]
    assert st["error"] in (pose / "train_stderr.log").read_text()


def test_preparing_crops_with_a_dead_process_is_marked_failed(project):
    data_dir, model_base = project
    pose = make_pose(model_base, data_dir)
    (pose / "train_status.json").write_text(json.dumps({"status": "PREPARING_CROPS", "pid": 2**22 + 12345}))
    train_scheduler._mark_defunct_failed(model_base, "proj")
    assert status_of(pose)["status"] == "FAILED"


def test_detector_trained_outside_the_app_runs_when_it_has_a_checkpoint(project):
    """A detector copied in (trained with the CLI) has no train_status.json; a checkpoint means it trained."""
    data_dir, model_base = project
    det = make_model(model_base, data_dir, "det", "COMPLETED")
    (det / "train_status.json").unlink()
    ckpt = det / "tb_logs" / "test" / "version_0" / "checkpoints"
    ckpt.mkdir(parents=True)
    (ckpt / "epoch=9-step=10.ckpt").write_bytes(b"")
    pose = make_pose(model_base, data_dir)

    assert train_scheduler._next_launchable(model_base) == pose


def test_detector_without_status_or_checkpoint_fails_its_pose_model_instead_of_waiting(project):
    data_dir, model_base = project
    det = make_model(model_base, data_dir, "det", "COMPLETED")
    (det / "train_status.json").unlink()
    pose = make_pose(model_base, data_dir)

    assert train_scheduler._next_launchable(model_base) is None

    st = status_of(pose)
    assert st["status"] == "FAILED"
    assert "no checkpoint" in st["error"]
