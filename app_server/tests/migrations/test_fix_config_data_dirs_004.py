from pathlib import Path

import yaml

from litpose_app.datatypes import ProjectPaths
from litpose_app.migrations.fix_config_data_dirs_004 import migrate, needs_migration


def _write_config(path: Path, data_dir: str, video_dir: str | None = None) -> None:
    data: dict = {"data": {"data_dir": data_dir}}
    if video_dir is not None:
        data["data"]["video_dir"] = video_dir
    path.write_text(yaml.dump(data, default_flow_style=False, sort_keys=False))


def test_needs_migration_false_when_correct(tmp_path):
    model_dir = tmp_path / "models" / "seed1"
    model_dir.mkdir(parents=True)
    _write_config(model_dir / "config.yaml", str(tmp_path))
    paths = ProjectPaths(data_dir=tmp_path)
    assert needs_migration(paths) is False


def test_needs_migration_true_when_stale(tmp_path):
    model_dir = tmp_path / "models" / "seed1"
    model_dir.mkdir(parents=True)
    _write_config(model_dir / "config.yaml", "/old/path")
    paths = ProjectPaths(data_dir=tmp_path)
    assert needs_migration(paths) is True


def test_needs_migration_no_models(tmp_path):
    paths = ProjectPaths(data_dir=tmp_path)
    assert needs_migration(paths) is False


def test_migrate_updates_data_dir(tmp_path):
    model_dir = tmp_path / "models" / "seed1"
    model_dir.mkdir(parents=True)
    _write_config(model_dir / "config.yaml", "/old/data")
    paths = ProjectPaths(data_dir=tmp_path)
    migrate(paths)
    result = yaml.safe_load((model_dir / "config.yaml").read_text())
    assert result["data"]["data_dir"] == str(tmp_path)


def test_migrate_updates_video_dir_with_prefix(tmp_path):
    model_dir = tmp_path / "models" / "seed1"
    model_dir.mkdir(parents=True)
    old_data = "/old/data"
    _write_config(model_dir / "config.yaml", old_data, video_dir="/old/data/videos")
    paths = ProjectPaths(data_dir=tmp_path)
    migrate(paths)
    result = yaml.safe_load((model_dir / "config.yaml").read_text())
    assert result["data"]["video_dir"] == str(tmp_path / "videos")


def test_migrate_warns_video_dir_no_prefix(tmp_path, caplog):
    model_dir = tmp_path / "models" / "seed1"
    model_dir.mkdir(parents=True)
    unrelated_video = "/completely/different/path/videos"
    _write_config(model_dir / "config.yaml", "/old/data", video_dir=unrelated_video)
    paths = ProjectPaths(data_dir=tmp_path)
    migrate(paths)
    result = yaml.safe_load((model_dir / "config.yaml").read_text())
    # data_dir updated, video_dir left unchanged
    assert result["data"]["data_dir"] == str(tmp_path)
    assert result["data"]["video_dir"] == unrelated_video
    assert "Could not migrate video_dir" in caplog.text


def test_migrate_skips_already_correct(tmp_path):
    model_dir = tmp_path / "models" / "seed1"
    model_dir.mkdir(parents=True)
    cfg = model_dir / "config.yaml"
    _write_config(cfg, str(tmp_path), video_dir=str(tmp_path / "videos"))
    original = cfg.read_text()
    paths = ProjectPaths(data_dir=tmp_path)
    migrate(paths)
    assert cfg.read_text() == original


def test_migrate_handles_bad_yaml(tmp_path, caplog):
    model_dir = tmp_path / "models" / "seed1"
    model_dir.mkdir(parents=True)
    (model_dir / "config.yaml").write_text("invalid: yaml: : content")
    paths = ProjectPaths(data_dir=tmp_path)
    migrate(paths)  # should not raise
    assert "Failed to fix config data dirs" in caplog.text


def test_migrate_nested_model_dir(tmp_path):
    # 2 levels deep (grandchild): models/2024-01-01/10-00-00/config.yaml
    nested = tmp_path / "models" / "2024-01-01" / "10-00-00"
    nested.mkdir(parents=True)
    _write_config(nested / "config.yaml", "/old/data", video_dir="/old/data/vids")
    paths = ProjectPaths(data_dir=tmp_path)
    migrate(paths)
    result = yaml.safe_load((nested / "config.yaml").read_text())
    assert result["data"]["data_dir"] == str(tmp_path)
    assert result["data"]["video_dir"] == str(tmp_path / "vids")


def test_migrate_no_video_dir_field(tmp_path):
    model_dir = tmp_path / "models" / "seed1"
    model_dir.mkdir(parents=True)
    _write_config(model_dir / "config.yaml", "/old/data")
    paths = ProjectPaths(data_dir=tmp_path)
    migrate(paths)
    result = yaml.safe_load((model_dir / "config.yaml").read_text())
    assert result["data"]["data_dir"] == str(tmp_path)
    assert "video_dir" not in result["data"]


# --- Crop and zoom -----------------------------------------------------------------------
# A trained crop-and-zoom pose model's config points into its detector's folder
# (litpose train --detector_model saves it so). A moved project keeps them working.


def _cropzoom_project(tmp_path: Path, old_root: str = "/old/project"):
    from litpose_app.cropzoom import CropZoomConfig, DetectorConfig, write_cropzoom, write_detector

    models = tmp_path / "models"
    det = models / "det"
    det.mkdir(parents=True)
    det_config = {
        "data": {
            "data_dir": old_root,
            "video_dir": f"{old_root}/videos",
            "csv_file": f"{old_root}/models/det/detector_labels.csv",
        }
    }
    (det / "config.yaml").write_text(yaml.dump(det_config, sort_keys=False))
    write_detector(det, DetectorConfig(keypoints=["a", "b"], label_file="CollectedData.csv"))

    pose = models / "pose"
    pose.mkdir()
    old_det = f"{old_root}/models/det"
    pose_config = {
        "data": {
            "data_dir": f"{old_det}/cropped_images",
            "video_dir": f"{old_det}/cropped_videos",
            "csv_file": f"{old_det}/image_preds/CollectedData.csv/cropped_CollectedData.csv",
        },
        "eval": {"test_videos_directory": f"{old_det}/cropped_videos"},
    }
    (pose / "config.yaml").write_text(yaml.dump(pose_config, sort_keys=False))
    write_cropzoom(pose, CropZoomConfig(detector="det", crop_ratio=2.0))
    return det, pose


def test_moved_project_points_crop_and_zoom_models_at_the_current_detector(tmp_path):
    det, pose = _cropzoom_project(tmp_path)
    paths = ProjectPaths(data_dir=tmp_path)
    assert needs_migration(paths) is True

    migrate(paths)

    pose_cfg = yaml.safe_load((pose / "config.yaml").read_text())
    assert pose_cfg["data"] == {
        "data_dir": str(det / "cropped_images"),
        "video_dir": str(det / "cropped_videos"),
        "csv_file": str(det / "image_preds" / "CollectedData.csv" / "cropped_CollectedData.csv"),
    }
    assert pose_cfg["eval"]["test_videos_directory"] == str(det / "cropped_videos")
    det_cfg = yaml.safe_load((det / "config.yaml").read_text())
    assert det_cfg["data"]["data_dir"] == str(tmp_path)
    assert det_cfg["data"]["csv_file"] == str(det / "detector" / "detector_labels.csv")
    # Nothing left to do; a crop-and-zoom pose model is not "stale" for pointing at its detector.
    assert needs_migration(paths) is False


def test_untrained_crop_and_zoom_model_in_a_moved_project_gets_the_ordinary_fix(tmp_path):
    """A pose model still PENDING (detector present) trains from the project label file.

    Pointing it at the detector's crops would crop them again (labels shifted twice).
    """
    import json

    det, pose = _cropzoom_project(tmp_path)
    pending = {
        "data": {
            "data_dir": "/old/project",
            "video_dir": "/old/project/videos",
            "csv_file": "CollectedData.csv",
        }
    }
    (pose / "config.yaml").write_text(yaml.dump(pending, sort_keys=False))
    (pose / "train_status.json").write_text(json.dumps({"status": "PENDING"}))
    paths = ProjectPaths(data_dir=tmp_path)
    assert needs_migration(paths) is True

    migrate(paths)

    data = yaml.safe_load((pose / "config.yaml").read_text())["data"]
    assert data["data_dir"] == str(tmp_path)
    assert data["video_dir"] == str(tmp_path / "videos")
    assert data["csv_file"] == "CollectedData.csv"
    assert needs_migration(paths) is False


def test_untrained_crop_and_zoom_model_in_place_is_left_alone(tmp_path):
    det, pose = _cropzoom_project(tmp_path)
    here = {"data": {"data_dir": str(tmp_path), "csv_file": "CollectedData.csv"}}
    (pose / "config.yaml").write_text(yaml.dump(here, sort_keys=False))
    before = (pose / "config.yaml").read_text()
    paths = ProjectPaths(data_dir=tmp_path)
    migrate(paths)
    assert (pose / "config.yaml").read_text() == before


def test_crop_and_zoom_model_with_its_detector_gone_is_not_pointed_at_the_project(tmp_path):
    """Its crops are gone with the detector; the project's full frames would be the wrong data."""
    det, pose = _cropzoom_project(tmp_path)
    import shutil

    shutil.rmtree(det)
    before = (pose / "config.yaml").read_text()
    paths = ProjectPaths(data_dir=tmp_path)
    assert needs_migration(paths) is False
    migrate(paths)
    assert (pose / "config.yaml").read_text() == before
