"""Train a crop-and-zoom pose model: make its crops with the detector, then ``litpose train``.

The detector predicts on the labeled frames (``litpose predict``), LP's inference box
stage turns those predictions into boxes with the confidence threshold
(``write_training_boxes``, through ``lp_boxes``), and ``litpose crop`` crops the labeled
frames. Then it checks how many labels fall inside the crops.

Run by the train scheduler as one process (``python -m litpose_app.tasks.cropzoom_train
<model_dir> <detector_dir>``), so the scheduler's GPU lock covers the whole chain. Output
goes to the model's train_stdout.log / train_stderr.log (the scheduler's redirects).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pandas as pd
import yaml

from litpose_app import cropzoom, lp_boxes
from litpose_app.routes.models import TrainStatus
from litpose_app.train_scheduler import _write_status


def _say(line: str) -> None:
    print(f"=== {line} ===", flush=True)


def _fail(model_dir: Path, message: str) -> None:
    print(f"[LPA] {message}", file=sys.stderr, flush=True)
    _write_status(
        model_dir / "train_status.json",
        TrainStatus(status="FAILED", pid=os.getpid(), error=message),
    )


def _run_lp(model_dir: Path, cz: cropzoom.CropZoomConfig, cmd: list[str]) -> int:
    _say("Crop and zoom: " + " ".join(cmd))
    ret = subprocess.call(cmd, cwd=str(model_dir))
    if ret != 0:
        _fail(
            model_dir,
            f"Crop and zoom: `litpose {cmd[1]}` on detector '{cz.detector}' exited {ret}; see the log.",
        )
    return ret


def write_training_boxes(
    preds_csv: Path, bbox_csv: Path, cz: cropzoom.CropZoomConfig, frame_hw: tuple[int, int]
) -> dict:
    """Write ``bbox.csv`` for ``litpose crop --bbox_dir`` from the detector's predictions.

    The boxes come from LP's ``KeypointBboxStage`` (``lp_boxes``). The format is
    create_bbox's: the frame paths as index, then integer ``x,y,h,w``. Returns counts for
    the log: frames, fallback frames, median and 90th percentile box side.
    """
    preds = cropzoom.read_predictions(preds_csv)
    bodyparts = list(dict.fromkeys(c[1] for c in preds.columns if c[2] == "x"))
    anchors = cz.anchor_keypoints or bodyparts
    missing = [kp for kp in anchors if kp not in bodyparts]
    if missing:
        raise ValueError(f"the detector's predictions have no keypoint {', '.join(missing)}")
    scorer = preds.columns[0][0]
    xy = cropzoom.keypoint_xy(preds, anchors)
    confidence = preds[[(scorer, kp, "likelihood") for kp in anchors]].to_numpy(dtype=float)
    boxes, fallback = lp_boxes.anchor_boxes(xy, confidence, anchors, cz, frame_hw)
    out = pd.DataFrame(boxes, index=pd.Index(list(preds.index)), columns=["x", "y", "h", "w"])
    tmp = bbox_csv.with_suffix(".csv.tmp")
    out.to_csv(tmp, lineterminator="\n")
    os.replace(tmp, bbox_csv)
    sides = boxes[:, 2] if len(boxes) else np.zeros(1)
    return {
        "frames": len(boxes),
        "fallback": fallback,
        "median": float(np.median(sides)),
        "p90": float(np.percentile(sides, 90)),
    }


def _frame_hw(data_dir: Path, preds_csv: Path) -> tuple[int, int]:
    """Height and width of the first labeled frame (the full-frame box before any usable one)."""
    first = cropzoom.read_predictions(preds_csv).index[0]
    img = cv2.imread(str(data_dir / first))
    if img is None:
        raise ValueError(f"could not read {data_dir / first}")
    return img.shape[0], img.shape[1]


def run(model_dir: Path, det_dir: Path) -> int:
    """Run the chain; returns the exit code (0 when the pose model trained)."""
    status_path = model_dir / "train_status.json"
    _write_status(status_path, TrainStatus(status="PREPARING_CROPS", pid=os.getpid()))
    (model_dir / cropzoom.COVERAGE_FILE).unlink(missing_ok=True)

    try:
        cz = cropzoom.read_cropzoom(model_dir)
        if cz is None:
            raise ValueError(f"{cropzoom.CROPZOOM_FILE} is missing")
        config = yaml.safe_load((model_dir / "config.yaml").read_text()) or {}
        pose_csv = cropzoom.label_csv_path(config)
        det = cropzoom.read_detector(det_dir)
        if det is not None:
            # The detector predicts on a label file with its own keypoints, rewritten from
            # the pose model's label file so that every frame to crop gets a box.
            det_csv = det_dir / cropzoom.DETECTOR_LABELS
            _say(f"Crop and zoom: writing {det_csv.name} ({', '.join(det.keypoints)}) from {pose_csv.name}")
            cropzoom.write_detector_labels(pose_csv, det.keypoints, det_csv)
        else:
            det_csv = pose_csv
        predict_cmd, crop_cmd = cropzoom.crop_prep_commands(det_dir, det_csv, pose_csv)
        data_dir = Path((config.get("data") or {}).get("data_dir") or ".")
    except Exception as e:
        _fail(model_dir, f"Crop and zoom: could not prepare the crops: {e}")
        return 1

    if (ret := _run_lp(model_dir, cz, predict_cmd)) != 0:
        return ret

    preds_dir = cropzoom.detector_preds_dir(det_dir, det_csv)
    try:
        preds_csv = preds_dir / "predictions.csv"
        _say(
            f"Crop and zoom: writing {preds_dir / 'bbox.csv'} (anchors below detector confidence "
            f"{cz.confidence_thresh} left out)"
        )
        conf = cropzoom.mean_confidence(cropzoom.read_predictions(preds_csv))
        for warning in cropzoom.low_confidence_warnings(conf, cz.anchor_keypoints, cz.detector):
            print(f"[LPA] Warning: {warning}", flush=True)
        stats = write_training_boxes(
            preds_csv, preds_dir / "bbox.csv", cz, _frame_hw(data_dir, preds_csv)
        )
        print(
            f"[LPA] {stats['frames']} boxes: median side {stats['median']:.0f} px, 90th percentile "
            f"{stats['p90']:.0f} px; {stats['fallback']} frames had too few usable anchors "
            "and reused the previous box.",
            flush=True,
        )
    except Exception as e:
        _fail(model_dir, f"Crop and zoom: could not write the boxes from detector '{cz.detector}': {e}")
        return 1

    try:
        # The coverage gate: warn (don't fail) when labels fall outside their training crop.
        coverage = cropzoom.label_coverage(
            cropzoom.read_predictions(pose_csv), pd.read_csv(preds_dir / "bbox.csv", index_col=0)
        )
        for kp, share in coverage.items():
            print(f"[LPA] {kp}: {share:.1%} of its labels inside the training crops", flush=True)
        low = cropzoom.low_coverage(coverage)
        if low:
            print(
                f"[LPA] Warning: under {cropzoom.MIN_COVERAGE:.0%} of the labels of {', '.join(low)} "
                "are inside the training crops; a larger crop size would keep them.",
                flush=True,
            )
        cropzoom.write_coverage(model_dir, coverage)
    except Exception as e:
        print(f"[LPA] Could not measure label coverage: {e}", flush=True)

    if (ret := _run_lp(model_dir, cz, crop_cmd)) != 0:
        return ret

    cmd = cropzoom.train_command(model_dir / "config.yaml", model_dir, det_dir)
    _say("Crop and zoom: " + " ".join(cmd))
    _write_status(status_path, TrainStatus(status="STARTED", pid=os.getpid()))
    return subprocess.call(cmd, cwd=str(model_dir))


def main() -> None:
    model_dir, det_dir = (Path(a) for a in sys.argv[1:3])
    sys.exit(run(model_dir, det_dir))


if __name__ == "__main__":
    main()
