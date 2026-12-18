import typing as t
from pathlib import Path

import pytest
import tomli_w
import yaml
from fastapi.testclient import TestClient

from litpose_app import deps
from litpose_app.rootconfig import RootConfig


@pytest.fixture()
def client() -> t.Iterator[TestClient]:
    """Synchronous TestClient bound to the real FastAPI app."""
    from litpose_app.main import app as _app

    # No lifespan
    yield TestClient(_app)


@pytest.fixture(scope="function", autouse=True)
def override_config(tmp_path) -> t.Iterator[RootConfig]:
    """Redirect Config paths to a temp file for IO isolation."""
    from litpose_app.main import app as _app

    lp_system_dir = tmp_path / ".lightning-pose"
    lp_system_dir.mkdir(parents=True, exist_ok=True)

    # Instantiate config - this will trigger directory creation in RootConfig's validator
    config = RootConfig(LP_SYSTEM_DIR=lp_system_dir)

    _app.dependency_overrides = {}
    _app.dependency_overrides[deps.root_config] = lambda: config

    try:
        yield config
    finally:
        _app.dependency_overrides.pop(deps.root_config, None)


@pytest.fixture
def register_project(override_config: RootConfig, tmp_path):
    """Fixture to register a project in the temporary projects.toml."""

    def _register(
        project_key: str,
        data_dir: Path | None = None,
        views: list[str] | None = None,
        keypoints: list[str] | None = None,
        pretrained: str | None = None,
    ) -> Path:
        if data_dir is None:
            data_dir = tmp_path / project_key / "data"

        data_dir.mkdir(parents=True, exist_ok=True)

        # Create project.yaml
        config_data = {
            "view_names": views if views is not None else ["camA", "camB"],
            "keypoint_names": keypoints or ["nose", "tail"],
        }
        if pretrained is not None:
            config_data["pretrained"] = pretrained
        with open(data_dir / "project.yaml", "w") as f:
            yaml.safe_dump(config_data, f)

        # Update projects.toml
        projects_toml_path = override_config.PROJECTS_TOML_PATH
        if projects_toml_path.exists():
            import tomli

            with open(projects_toml_path, "rb") as f:
                projects = tomli.load(f)
        else:
            projects = {}

        projects[project_key] = {"data_dir": str(data_dir)}
        with open(projects_toml_path, "wb") as f:
            tomli_w.dump(projects, f)

        return data_dir

    return _register


_HF_STUB = """# Stub of huggingface_hub for tests: a cache folder of its own, never the network.
import os
from pathlib import Path


def try_to_load_from_cache(repo_id, filename, **kwargs):
    path = Path(os.environ["LPA_TEST_HF_CACHE"]) / repo_id / filename
    return str(path) if path.exists() else None


def hf_hub_download(repo_id, filename, **kwargs):
    raise OSError("offline (test stub)")
"""


@pytest.fixture
def published_model_in_hf_cache(tmp_path, monkeypatch):
    """Put LP's ``config.yaml`` of a published model where ``huggingface_hub`` finds it.

    A stub ``huggingface_hub`` stands in for the real one (CI doesn't install LP, which
    brings it), in this process and in the predict wrapper's (through PYTHONPATH)."""
    import importlib.util
    import os
    import sys

    stub_dir = tmp_path / "hf_stub"
    (stub_dir / "huggingface_hub").mkdir(parents=True)
    (stub_dir / "huggingface_hub" / "__init__.py").write_text(_HF_STUB)
    cache = tmp_path / "hf_cache"
    cache.mkdir()
    monkeypatch.setenv("LPA_TEST_HF_CACHE", str(cache))
    monkeypatch.setenv(
        "PYTHONPATH", os.pathsep.join(filter(None, [str(stub_dir), os.environ.get("PYTHONPATH")]))
    )
    spec = importlib.util.spec_from_file_location(
        "huggingface_hub", stub_dir / "huggingface_hub" / "__init__.py"
    )
    stub = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(stub)
    monkeypatch.setitem(sys.modules, "huggingface_hub", stub)

    def _put(name: str, backbone: str) -> Path:
        config = cache / "paninski-lab" / name / "config.yaml"
        config.parent.mkdir(parents=True)
        config.write_text(f"model:\n  model_type: heatmap\n  backbone: {backbone}\n")
        return config

    return _put
