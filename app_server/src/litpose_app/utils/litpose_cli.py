"""Find LP's ``litpose`` command."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def litpose_executable() -> str:
    """``litpose`` from PATH, else the one installed beside this Python.

    The second case is a server started by its environment's full path without
    activating the environment, so its ``bin`` (``Scripts`` on Windows) isn't on PATH.
    Not found either way: plain ``litpose``, so the error names it."""
    found = shutil.which("litpose")
    if found:
        return found
    here = Path(sys.executable).parent
    beside = shutil.which("litpose", path=os.pathsep.join([str(here), str(here / "Scripts")]))
    return beside or "litpose"
