"""Inference and crop and zoom on the installed Lightning Pose version.

``--batch_size`` exists in LP 2.4.0 and later; older LP takes the batch size as
``--overrides dali.<base|context>.predict.sequence_length=B``. Crop and zoom
(``--detector`` / ``--detector_model``) needs LP 2.4.4.
"""

from __future__ import annotations

import pytest

from litpose_app import lp_version
from litpose_app.utils.inference.predict_wrapper import batch_args


@pytest.mark.parametrize(
    "version, context, expected",
    [
        ("2.4.4", False, ["--batch_size", "32"]),
        ("2.4.0", True, ["--batch_size", "32"]),
        ("2.5.0.dev3", False, ["--batch_size", "32"]),
        (None, False, ["--batch_size", "32"]),
        ("2.3.2", False, ["--overrides", "dali.base.predict.sequence_length=32"]),
        ("2.3.2", True, ["--overrides", "dali.context.predict.sequence_length=32"]),
        ("1.7.0", False, ["--overrides", "dali.base.predict.sequence_length=32"]),
    ],
)
def test_batch_size_flag_follows_the_lp_version(version, context, expected):
    assert batch_args(32, is_context=context, lp_version=version) == expected


@pytest.mark.parametrize(
    "version, ok",
    [("2.4.4", True), ("2.4.10", True), ("3.0", True), ("2.4.3", False), ("2.3.9", False), (None, True), ("weird", True)],
)
def test_crop_and_zoom_version_check(version, ok):
    assert (lp_version.cropzoom_problem(version) is None) is ok
    if not ok:
        assert "2.4.4" in lp_version.cropzoom_problem(version)
        assert version in lp_version.cropzoom_problem(version)
