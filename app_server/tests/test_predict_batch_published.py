"""``predict_batch`` for a model LP publishes (run by name, no project config.yaml)."""

from __future__ import annotations

import pytest
import yaml

from litpose_app.utils import predict_batch

NAME = "mightymouse-v14-base"


@pytest.fixture(autouse=True)
def cache_file(tmp_path, monkeypatch):
    monkeypatch.setenv("LITPOSE_PREDICT_BATCH_SIZE_CACHE", str(tmp_path / "cache.json"))


def test_a_folder_of_the_same_name_in_the_working_folder_changes_nothing(
    tmp_path, monkeypatch, published_model_in_hf_cache
):
    published_model_in_hf_cache(NAME, "vitb_dinov3")
    look_alike = tmp_path / "cwd" / NAME
    look_alike.mkdir(parents=True)
    (look_alike / "config.yaml").write_text(yaml.safe_dump({"model": {"backbone": "resnet50"}}))
    predict_batch.save_batch_size("gpu", NAME, 16)

    monkeypatch.chdir(tmp_path / "cwd")
    assert predict_batch.model_backbone(NAME) == "vitb_dinov3"
    assert predict_batch.cached_batch_size("gpu", NAME) == 16
    monkeypatch.chdir(tmp_path)
    assert predict_batch.cached_batch_size("gpu", NAME) == 16


def test_config_not_downloaded_yet_is_fetched_only_when_asked(
    tmp_path, monkeypatch, published_model_in_hf_cache
):
    """A copied project on a new computer: the wrapper fetches LP's small config.yaml
    first (the licence was confirmed, or inference wouldn't run); the server never does."""
    import huggingface_hub

    published_model_in_hf_cache("other", "resnet50")  # an empty cache for NAME
    config = tmp_path / "fetched.yaml"
    config.write_text(yaml.safe_dump({"model": {"backbone": "vitb_dinov3"}}))
    fetched = []

    def fake_download(repo_id, filename, **kwargs):
        fetched.append((repo_id, filename))
        return str(config)

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", fake_download)
    assert predict_batch.automatic_batch_size("gpu", NAME) == predict_batch.GPU_START_BATCH_SIZE
    assert fetched == []
    assert predict_batch.automatic_batch_size("gpu", NAME, fetch_published=True) == 32
    assert fetched == [(f"paninski-lab/{NAME}", "config.yaml")]


def test_a_failed_fetch_starts_where_an_unknown_model_does(monkeypatch, published_model_in_hf_cache):
    import huggingface_hub

    published_model_in_hf_cache("other", "resnet50")

    def offline(*args, **kwargs):
        raise OSError("offline")

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", offline)
    assert predict_batch.automatic_batch_size("gpu", NAME, fetch_published=True) == 96


def test_the_org_matches_lps_hub():
    """LP_HF_ORG copies hub.HF_ORG so the server needn't import torch: notice if LP moves."""
    hub = pytest.importorskip("lightning_pose.models.hub")
    assert predict_batch.LP_HF_ORG == hub.HF_ORG
