"Fix data.data_dir and data.video_dir in model config.yaml to match current project data_dir"

from __future__ import annotations

import logging
from pathlib import Path

import yaml

from litpose_app import cropzoom
from litpose_app.datatypes import ProjectPaths

logger = logging.getLogger(__name__)

MIGRATION_ID = "004_fix_config_data_dirs"
DESCRIPTION = "Fix data.data_dir and data.video_dir in model config.yaml to match current project data_dir"


def _find_model_configs(model_dir: Path) -> list[Path]:
    """Find all config.yaml files under model_dir (up to 2 levels deep)."""
    configs = []
    if not model_dir.is_dir():
        return configs
    for child in model_dir.iterdir():
        if not child.is_dir():
            continue
        cfg = child / "config.yaml"
        if cfg.is_file():
            configs.append(cfg)
        else:
            # One level deeper (e.g. outputs/YYYY-MM-DD/HH-MM-SS/)
            for grandchild in child.iterdir():
                if grandchild.is_dir() and (grandchild / "config.yaml").is_file():
                    configs.append(grandchild / "config.yaml")
    return configs


def _fix(cfg: Path, data: dict, paths: ProjectPaths) -> bool:
    """Fix one parsed model config in place for the project's current folders. Returns whether it changed.

    - Ordinary models: data_dir is the project data folder; video_dir moves with it.
    - A crop-and-zoom pose model (cropzoom.yaml) that has trained: its paths point into its
      detector's current folder (cropped images and labels); with its detector gone, it is
      left alone. Untrained, it still trains from the project labels: the ordinary fix.
    - A detector on a keypoint subset (detector.yaml): its label file is in its own folder.
    """
    data_section = data.get("data")
    if not isinstance(data_section, dict):
        return False
    model_dir = cfg.parent

    cz = cropzoom.read_cropzoom(model_dir)
    if cz is not None and cropzoom.is_trained_pose_config(data):
        det_dir = paths.model_dir / cz.detector
        if not (det_dir / "config.yaml").is_file():
            return False
        return cropzoom.repoint_pose_config(data, det_dir)

    changed = False
    if "data_dir" in data_section and data_section["data_dir"] != str(paths.data_dir):
        old_data_dir = data_section["data_dir"]
        new_data_dir = str(paths.data_dir)
        data_section["data_dir"] = new_data_dir
        changed = True
        logger.info("Updated data_dir: %s -> %s in %s", old_data_dir, new_data_dir, cfg)

        old_video_dir = data_section.get("video_dir")
        if old_video_dir is not None:
            try:
                relative_suffix = Path(old_video_dir).relative_to(Path(old_data_dir))
                new_video_dir = str(paths.data_dir / relative_suffix)
                data_section["video_dir"] = new_video_dir
                logger.info(
                    "Updated video_dir: %s -> %s in %s", old_video_dir, new_video_dir, cfg
                )
            except ValueError:
                logger.warning(
                    "Could not migrate video_dir %r in %s: not relative to old data_dir %r",
                    old_video_dir,
                    cfg,
                    old_data_dir,
                )

    if (model_dir / cropzoom.DETECTOR_FILE).is_file():
        labels = str(model_dir / cropzoom.DETECTOR_LABELS)
        if data_section.get("csv_file") != labels:
            data_section["csv_file"] = labels
            changed = True
    return changed


def needs_migration(paths: ProjectPaths) -> bool:
    """Return True if any model config.yaml names stale folders (see ``_fix``)."""
    for cfg in _find_model_configs(paths.model_dir):
        try:
            data = yaml.safe_load(cfg.read_text())
            if isinstance(data, dict) and _fix(cfg, data, paths):
                return True
        except Exception:
            continue
    return False


def migrate(paths: ProjectPaths) -> None:
    """Point each model config.yaml at the project's current folders (see ``_fix``)."""
    for cfg in _find_model_configs(paths.model_dir):
        try:
            data = yaml.safe_load(cfg.read_text())
            if not isinstance(data, dict):
                continue
            if _fix(cfg, data, paths):
                cfg.write_text(yaml.dump(data, default_flow_style=False, sort_keys=False))
        except Exception:
            logger.exception("Failed to fix config data dirs for %s", cfg)
