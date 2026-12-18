"""Finding LP's ``litpose`` command when the server's environment isn't activated."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from litpose_app.utils.litpose_cli import litpose_executable


def _make_command(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    name = "litpose.exe" if os.name == "nt" else "litpose"
    command = folder / name
    command.write_text("#!/bin/sh\n")
    command.chmod(0o755)
    return command


def test_litpose_beside_this_python_is_found_when_path_lacks_it(tmp_path, monkeypatch):
    """A server started as /env/bin/python (or /env/bin/litpose run_app) without
    activating the env: inference and training must still find /env/bin/litpose."""
    env_bin = tmp_path / "env" / "bin"
    command = _make_command(env_bin)
    monkeypatch.setenv("PATH", str(tmp_path / "elsewhere"))
    monkeypatch.setattr(sys, "executable", str(env_bin / "python"))
    assert Path(litpose_executable()) == command


def test_litpose_on_path_comes_first(tmp_path, monkeypatch):
    on_path = _make_command(tmp_path / "on_path")
    _make_command(tmp_path / "env" / "bin")
    monkeypatch.setenv("PATH", str(on_path.parent))
    monkeypatch.setattr(sys, "executable", str(tmp_path / "env" / "bin" / "python"))
    assert Path(litpose_executable()) == on_path


def test_not_found_anywhere_stays_plain_litpose(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(sys, "executable", str(tmp_path / "python"))
    assert litpose_executable() == "litpose"
