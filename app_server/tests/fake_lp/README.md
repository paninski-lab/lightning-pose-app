A stand-in for `torch` and `lightning_pose.pipelines.stages.KeypointBboxStage`, for tests
that run where Lightning Pose isn't installed (CI). It records how LPA calls LP's box stage
(constructor arguments, confidences, frame size) in `$FAKE_LP_STAGE_LOG` and returns a plain
box: centred on the mean of the anchors it is given, side `crop_height` or 6. It does not
reproduce LP's rule; tests of that rule run against the real LP (`pytest.importorskip`).
The crop-chain tests put this folder first on the chain process's PYTHONPATH; in-process
tests use the `fake_lp` fixture in conftest.py.
