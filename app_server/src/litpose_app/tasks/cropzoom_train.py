"""Train a crop-and-zoom pose model: crops from its detector, then ``litpose train``.

The train scheduler runs this as one process under the GPU lock
(``python -m litpose_app.tasks.cropzoom_train <model_dir> <detector_dir>``), with output in
the model's train_stdout.log / train_stderr.log. It writes train_status.json only to fail.

The chain works from a copy of the label file taken when it starts, in the pose model's
``detector_preds/`` folder, so a frame labeled meanwhile can't reach the crops without a box.
The detector's predictions and boxes go to the same folder (``litpose predict --output-dir``),
leaving the detector's own LP evaluation in ``<detector>/image_preds`` alone. ``litpose crop``
still writes the crops into the detector's folder, where ``litpose train --detector_model``
looks for them by the label file's name.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from litpose_app import cropzoom, lp_boxes
from litpose_app.routes.models import TrainStatus
from litpose_app.utils.litpose_cli import litpose_executable

TRAIN_OVERRIDES = ["eval.predict_vids_after_training=false"]  # no cropped videos
WORK_DIR = "detector_preds"  # in the pose model: label snapshot, detector predictions, boxes


def _fail(model_dir: Path, message: str) -> int:
    print(f"[LPA] {message}", file=sys.stderr, flush=True)
    tmp = model_dir / "train_status.json.chain.tmp"
    tmp.write_text(TrainStatus(status="FAILED", pid=os.getpid(), error=message).model_dump_json())
    os.replace(tmp, model_dir / "train_status.json")
    return 1


def _run(cmd: list[str], model_dir: Path) -> int:
    print(f"=== Crop and zoom: {' '.join(cmd)} ===", flush=True)
    return subprocess.call(cmd, cwd=str(model_dir))


def write_boxes(preds_dir: Path, csv: Path, data_dir: Path, cz: cropzoom.CropZoomConfig) -> None:
    """Write ``bbox.csv`` into ``preds_dir`` from the detector's predictions there on ``csv``;
    log label coverage."""
    preds = cropzoom.read_labels(preds_dir / "predictions.csv")
    keypoints = cropzoom.keypoint_names(preds)
    scorer = preds.columns[0][0]
    confidence = preds[[(scorer, kp, "likelihood") for kp in keypoints]].to_numpy(dtype=float)
    boxes = lp_boxes.training_boxes(
        cropzoom.keypoint_xy(preds, keypoints), confidence, keypoints, cz,
        cropzoom.frame_hw(data_dir, preds.index[0]),
    )
    out = pd.DataFrame(boxes, index=preds.index, columns=["x", "y", "h", "w"])
    out.index.name = None
    out.to_csv(preds_dir / "bbox.csv")

    labels = cropzoom.read_labels(csv).loc[preds.index]
    xy = cropzoom.keypoint_xy(labels, cropzoom.keypoint_names(labels))
    x0, y0, h, w = (boxes[:, i, None] for i in range(4))
    inside = (xy[..., 0] >= x0) & (xy[..., 0] < x0 + w) & (xy[..., 1] >= y0) & (xy[..., 1] < y0 + h)
    labeled = np.isfinite(xy).all(axis=2)
    for i, kp in enumerate(cropzoom.keypoint_names(labels)):
        if labeled[:, i].any():
            share = inside[labeled[:, i], i].mean()
            print(f"[LPA] {kp}: {share:.1%} of labels inside the training crops", flush=True)


def run(model_dir: Path, det_dir: Path) -> int:
    """Run the chain; returns the exit code (0 when the pose model trained)."""
    try:
        cz = cropzoom.read_cropzoom(model_dir)
        config = yaml.safe_load((model_dir / "config.yaml").read_text())
        csv = cropzoom.label_csv_path(config)
        data_dir = Path(config["data"]["data_dir"])
    except Exception as e:
        return _fail(model_dir, f"Crop and zoom: could not read the model's settings: {e}")

    work = model_dir / WORK_DIR
    snapshot = work / csv.name  # same name: LP keys its outputs by it
    try:
        work.mkdir(exist_ok=True)
        shutil.copyfile(csv, snapshot)
    except Exception as e:
        return _fail(model_dir, f"Crop and zoom: could not copy the label file {csv}: {e}")
    preds_dir = work / "image_preds" / csv.name

    predict = [
        litpose_executable(), "predict", str(det_dir), str(snapshot), "--output-dir", str(work),
        "--overwrite", "--skip_viz",
    ]
    if (ret := _run(predict, model_dir)) != 0:
        message = f"Crop and zoom: litpose predict on detector '{cz.detector}' exited {ret}."
        if ret == 2:  # argparse usage error: LP before 2.5.0 has no --output-dir
            message += " Crop and zoom needs Lightning Pose 2.5.0 or later."
        return _fail(model_dir, message)
    try:
        write_boxes(preds_dir, snapshot, data_dir, cz)
    except Exception as e:
        return _fail(model_dir, f"Crop and zoom: could not write the training boxes: {e}")
    crop = [litpose_executable(), "crop", str(det_dir), str(snapshot), "--bbox_dir", str(preds_dir)]
    if (ret := _run(crop, model_dir)) != 0:
        return _fail(model_dir, f"Crop and zoom: litpose crop exited {ret}.")
    train = [
        litpose_executable(), "train", str(model_dir / "config.yaml"), "--output_dir", str(model_dir),
        "--detector_model", str(det_dir), "--overrides", *TRAIN_OVERRIDES,
    ]
    return _run(train, model_dir)


if __name__ == "__main__":
    sys.exit(run(Path(sys.argv[1]), Path(sys.argv[2])))
