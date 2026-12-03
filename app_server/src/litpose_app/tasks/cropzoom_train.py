"""Train a crop-and-zoom pose model: make its crops with the detector, then ``litpose train``.

Run by the train scheduler as one process (``python -m litpose_app.tasks.cropzoom_train
<model_dir> <detector_dir>``), so the scheduler's GPU lock covers the whole chain. Output
goes to the model's train_stdout.log / train_stderr.log (the scheduler's redirects).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import yaml

from litpose_app import cropzoom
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


def run(model_dir: Path, det_dir: Path) -> int:
    """Run the chain; returns the exit code (0 when the pose model trained)."""
    status_path = model_dir / "train_status.json"
    _write_status(status_path, TrainStatus(status="PREPARING_CROPS", pid=os.getpid()))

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
        commands = cropzoom.crop_prep_commands(det_dir, det_csv, pose_csv, cz)
    except Exception as e:
        _fail(model_dir, f"Crop and zoom: could not prepare the crops: {e}")
        return 1

    for cmd in commands:
        _say("Crop and zoom: " + " ".join(cmd))
        ret = subprocess.call(cmd, cwd=str(model_dir))
        if ret != 0:
            _fail(
                model_dir,
                f"Crop and zoom: `litpose {cmd[1]}` on detector '{cz.detector}' exited {ret}; see the log.",
            )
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
