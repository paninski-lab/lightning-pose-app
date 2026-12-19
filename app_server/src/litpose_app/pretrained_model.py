"""A pre-trained model added to a project: ``models/<name>/pretrained.yaml``.

The file names one of LP's published models by its fixed name (``mightymouse-v14-base``),
never by a moving alias (``mightymouse``), so later LP releases don't change what it runs.
The weights stay in the shared Hugging Face download cache; LP downloads them again on a
computer that doesn't have them (``litpose predict <name>``). Predictions go into the folder
like any model's (``video_preds/``), with ``--output-dir``.

Kept minimal on purpose: if LP starts recording the published model in its output folder
(paninski-lab/lightning-pose#545), this file may no longer be needed.
"""

from __future__ import annotations

import os
from pathlib import Path

import yaml

PRETRAINED_FILE = "pretrained.yaml"


def read_pretrained(model_dir: Path) -> str | None:
    """The published model's name, or None if this folder isn't a pre-trained model."""
    path = Path(model_dir) / PRETRAINED_FILE
    if not path.is_file():
        return None
    try:
        name = (yaml.safe_load(path.read_text()) or {}).get("model")
    except Exception:
        return None
    return name if isinstance(name, str) and name else None


def write_pretrained(model_dir: Path, name: str) -> None:
    """Create the folder and its ``pretrained.yaml`` (written to a .tmp file, then replaced)."""
    model_dir = Path(model_dir)
    model_dir.mkdir(parents=True, exist_ok=True)
    tmp = model_dir / (PRETRAINED_FILE + ".tmp")
    tmp.write_text(
        "# A pre-trained model published by Lightning Pose. Its weights are in the\n"
        "# Hugging Face download cache, not here; LP downloads them when needed.\n"
        + yaml.safe_dump({"model": name})
    )
    os.replace(tmp, model_dir / PRETRAINED_FILE)
