"""``utils/lp_hub.py``: the one process that imports LP's hub. LP is a stub here."""

from __future__ import annotations

import json
import sys
import types

import pytest

from litpose_app.utils import lp_hub


@pytest.fixture
def stub_lp(monkeypatch):
    """A stub LP 2.5 hub and Hugging Face cache, with only base fully downloaded."""
    hub = types.ModuleType("lightning_pose.models.hub")
    hub.HF_ORG = "org"
    hub.known_names = lambda: ["mightymouse", "mightymouse-v14-base", "mightymouse-v14-small"]
    hub.canonical_name = lambda n: "mightymouse-v14-base" if n == "mightymouse" else n
    checkpoint = types.ModuleType("lightning_pose.models.checkpoint")
    checkpoint.SAFETENSORS_NAME = "model.safetensors"
    checkpoint.BACKBONE_CONFIG_NAME = "backbone_config.json"
    models = types.ModuleType("lightning_pose.models")
    models.hub, models.checkpoint = hub, checkpoint
    cached = {
        ("org/mightymouse-v14-base", f)
        for f in ("config.yaml", "model.safetensors", "backbone_config.json")
    } | {("org/mightymouse-v14-small", "config.yaml"), ("org/mightymouse-v14-small", "model.safetensors")}
    hf = types.ModuleType("huggingface_hub")
    hf.try_to_load_from_cache = lambda repo, f: f"/hf/{repo}/{f}" if (repo, f) in cached else None
    monkeypatch.setitem(sys.modules, "lightning_pose", types.ModuleType("lightning_pose"))
    monkeypatch.setitem(sys.modules, "lightning_pose.models", models)
    monkeypatch.setitem(sys.modules, "lightning_pose.models.hub", hub)
    monkeypatch.setitem(sys.modules, "lightning_pose.models.checkpoint", checkpoint)
    monkeypatch.setitem(sys.modules, "huggingface_hub", hf)
    return hub


def _run(monkeypatch, capsys, *argv) -> tuple[int, dict]:
    monkeypatch.setattr(sys, "argv", ["lp_hub.py", *argv])
    code = 0
    try:
        lp_hub.main()
    except SystemExit as e:
        code = e.code
    return code, json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_info_lists_fixed_names_and_needs_every_file_lp_downloads(stub_lp, monkeypatch, capsys):
    code, info = _run(monkeypatch, capsys, "info")
    assert code == 0
    assert info["names"] == ["mightymouse-v14-base", "mightymouse-v14-small"]  # no alias
    # small lacks backbone_config.json, which LP's download includes
    assert info["cached"] == {"mightymouse-v14-base": True, "mightymouse-v14-small": False}
    # what the server needs to look in the cache again later, without LP
    assert info["files"] == ["config.yaml", "model.safetensors", "backbone_config.json"]
    assert info["hf_org"] == "org"


def test_a_failure_prints_one_plain_error_line(stub_lp, monkeypatch, capsys):
    def offline(name):
        raise OSError("Got: ConnectError: [Errno 111] Connection refused\nmore detail")

    stub_lp.download = offline
    code, out = _run(monkeypatch, capsys, "download", "mightymouse-v14-base")
    assert code == 1
    assert out == {"error": "OSError: Got: ConnectError: [Errno 111] Connection refused"}
