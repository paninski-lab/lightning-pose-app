from pathlib import Path
from unittest.mock import patch

import pytest

from litpose_app.routes.labeler.bundle_adjust import dump_as_string


def test_dump_reopens_without_a_live_temporary_file():
    import tempfile

    open_files = []
    original = tempfile.NamedTemporaryFile

    def tracked_file(*args, **kwargs):
        file = original(*args, **kwargs)
        open_files.append(file)
        return file

    class CameraGroup:
        def dump(self, path):
            if any(not file.closed and file.name == path for file in open_files):
                raise PermissionError("file is still open")
            Path(path).write_text("camera = 1\n")

    with patch("tempfile.NamedTemporaryFile", side_effect=tracked_file):
        assert dump_as_string(CameraGroup()) == "camera = 1\n"


def test_dump_cleans_up_after_failure():
    paths = []

    class CameraGroup:
        def dump(self, path):
            paths.append(Path(path))
            Path(path).write_text("partial")
            raise RuntimeError("failed")

    with pytest.raises(RuntimeError, match="failed"):
        dump_as_string(CameraGroup())
    assert paths and not paths[0].exists()
