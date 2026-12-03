"""Inference on a crop-and-zoom pose model runs `litpose predict --detector`, or is skipped with a reason."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from litpose_app.cropzoom import CropZoomConfig, write_cropzoom
from litpose_app.datatypes import Project, ProjectConfig, ProjectPaths
from litpose_app.routes import inference
from litpose_app.routes.inference import _build_infer_plan, _run_steps


def _project(data_dir: Path) -> Project:
    return Project(
        project_key="demo",
        paths=ProjectPaths(data_dir=data_dir),
        config=ProjectConfig(view_names=[]),
    )


def _model(data_dir: Path, name: str, status: str = "COMPLETED") -> Path:
    d = data_dir / "models" / name
    d.mkdir(parents=True)
    (d / "config.yaml").write_text(yaml.safe_dump({"model": {"model_type": "heatmap"}}))
    (d / "train_status.json").write_text(json.dumps({"status": status}))
    return d


def _pose(data_dir: Path, detector: str = "det", **box) -> Path:
    d = _model(data_dir, "pose")
    write_cropzoom(d, CropZoomConfig(detector=detector, **box))
    return d


def _videos(data_dir: Path, *names: str) -> None:
    (data_dir / "videos").mkdir(parents=True, exist_ok=True)
    for n in names:
        (data_dir / "videos" / f"{n}.mp4").write_bytes(b"")


def _run(monkeypatch, task_id: str, plan) -> list[list[str]]:
    ran: list[list[str]] = []
    monkeypatch.setattr(
        inference, "_run_subprocess_with_logging", lambda _task, cmd: ran.append(cmd) or 0
    )
    _run_steps(task_id, plan.steps, len(plan.steps), blocked=plan.blocked)
    return ran


def _without_lp_version(cmd: list[str]) -> list[str]:
    """The command without ``--lp_version X`` (present when LP is installed)."""
    if "--lp_version" not in cmd:
        return cmd
    i = cmd.index("--lp_version")
    return cmd[:i] + cmd[i + 2:]


def test_pose_model_runs_behind_its_detector(register_project, monkeypatch):
    data_dir = register_project("demo", views=[])
    _videos(data_dir, "s1")
    det = _model(data_dir, "det")
    _pose(data_dir, crop_ratio=2.0, anchor_keypoints=["l_paw", "r_paw"], detector_confidence_thresh=0.3)
    _model(data_dir, "plain")

    plan = _build_infer_plan(_project(data_dir), ["pose", "plain"], ["all"])
    ran = _run(monkeypatch, "cz-ok", plan)

    pose_cmd = _without_lp_version(next(c for c in ran if str(data_dir / "models" / "pose") in c))
    tail = pose_cmd[pose_cmd.index("--skip_viz") + 1:]
    assert tail == [
        "--detector", str(det),
        "--crop_ratio", "2.0",
        "--anchor_keypoints", "l_paw,r_paw",
        "--detector_confidence_thresh", "0.3",
    ]
    plain_cmd = next(c for c in ran if str(data_dir / "models" / "plain") in c)
    assert "--detector" not in plain_cmd
    assert inference._status_snapshot_dict("cz-ok")["error"] is None


def test_eks_member_on_a_detector_runs_behind_it(register_project, monkeypatch):
    data_dir = register_project("demo", views=[])
    _videos(data_dir, "s1")
    det = _model(data_dir, "det")
    _pose(data_dir, crop_size=320)
    eks = data_dir / "models" / "eks"
    eks.mkdir()
    (eks / "ensemble.yaml").write_text(yaml.safe_dump({"members": [{"id": "pose"}], "view_names": []}))

    plan = _build_infer_plan(_project(data_dir), ["eks"], ["all"])
    member = next(s for s in plan.steps if s.kind == "member")
    ran = _run(monkeypatch, "cz-eks", plan)
    assert member.model_dir.name == "pose"
    cmd = _without_lp_version(ran[0])
    assert cmd[cmd.index("--detector"):] == [
        "--detector", str(det), "--crop_size", "320", "--detector_confidence_thresh", "0.0",
    ]


def test_skipped_with_a_reason_when_the_detector_is_missing_or_unfinished(
    register_project, monkeypatch, client
):
    data_dir = register_project("demo", views=[])
    _videos(data_dir, "s1")
    _model(data_dir, "det", status="TRAINING")
    _pose(data_dir, detector="det", crop_ratio=2.0)

    plan = _build_infer_plan(_project(data_dir), ["pose"], ["all"])
    assert plan.steps == []
    assert len(plan.blocked) == 1 and "pose" in plan.blocked[0] and "has not finished" in plan.blocked[0]

    ran = _run(monkeypatch, "cz-blocked", plan)
    assert ran == []
    status = inference._status_snapshot_dict("cz-blocked")
    assert status["status"] == inference.InferenceStatus.COMPLETED
    assert "pose" in status["message"]
    assert any("has not finished" in line for line in status["logs"])

    # The Run inference dialog's preview says why, too.
    import shutil

    shutil.rmtree(data_dir / "models" / "det")
    res = client.post(
        "/app/v0/inference/resolve",
        json={"projectKey": "demo", "models": ["pose"], "sessions": ["all"]},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["runs"] == []
    assert len(body["blocked"]) == 1 and "not found" in body["blocked"][0]


def test_crop_and_zoom_needs_lp_2_4_4_and_others_still_run(register_project, monkeypatch):
    """On older LP (no --detector) the pose model is skipped with the reason; ordinary models run,
    and the wrapper is told the LP version so it can pick its batch-size flag."""
    data_dir = register_project("demo", views=[])
    _videos(data_dir, "s1")
    _model(data_dir, "det")
    _pose(data_dir, crop_ratio=2.0)
    _model(data_dir, "plain")
    monkeypatch.setattr(inference, "installed_lp_version", lambda: "2.3.1")

    plan = _build_infer_plan(_project(data_dir), ["pose", "plain"], ["all"])

    assert [s.model_dir.name for s in plan.steps] == ["plain"]
    assert len(plan.blocked) == 1
    assert "pose" in plan.blocked[0] and "2.4.4" in plan.blocked[0] and "2.3.1" in plan.blocked[0]
    ran = _run(monkeypatch, "cz-old-lp", plan)
    assert ran[0][ran[0].index("--lp_version") + 1] == "2.3.1"
