"""The installed Lightning Pose version, and what LPA features it supports."""

from __future__ import annotations

import importlib.metadata
import re

#: ``litpose predict --detector`` and ``litpose train --detector_model``.
CROPZOOM_MIN = (2, 4, 4)


def installed() -> str | None:
    """The installed lightning-pose version, or None when it can't be read."""
    try:
        return importlib.metadata.version("lightning-pose")
    except importlib.metadata.PackageNotFoundError:
        return None


def parse(version: str | None) -> tuple[int, int, int] | None:
    """``"2.4.4"`` / ``"2.4.4.dev1"`` -> (2, 4, 4); None when unknown or unparseable."""
    m = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?", version or "")
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)


def cropzoom_problem(version: str | None) -> str | None:
    """Why crop and zoom can't run on this LP, or None. An unknown version is given the benefit of the doubt."""
    v = parse(version)
    if v is None or v >= CROPZOOM_MIN:
        return None
    return f"crop and zoom needs Lightning Pose 2.4.4 or later (installed: {version})."
