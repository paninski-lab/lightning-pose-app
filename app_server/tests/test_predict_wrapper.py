import json
import subprocess
import sys
from pathlib import Path

import pytest

INFERENCE_DIR = Path(__file__).resolve().parent.parent / "src" / "litpose_app" / "utils" / "inference"


@pytest.fixture
def wrapper_paths():
    return {
        "wrapper": str(INFERENCE_DIR / "predict_wrapper.py"),
        "fake": str(INFERENCE_DIR / "fake_predict.py"),
    }


@pytest.fixture(autouse=True)
def cache_file(tmp_path, monkeypatch):
    """Point the wrapper's batch-size cache at tmp_path, away from the shared /tmp file."""
    path = tmp_path / "batch_size_cache.json"
    monkeypatch.setenv("LITPOSE_PREDICT_BATCH_SIZE_CACHE", str(path))
    return path

def create_model_dir(tmp_path, name, model_type, backbone="resnet50"):
    model_dir = tmp_path / name
    model_dir.mkdir()
    config_path = model_dir / "config.yaml"
    config_path.write_text(f"model:\n  model_type: {model_type}\n  backbone: {backbone}\n")
    return str(model_dir)

def run_wrapper(wrapper_path, model_dir, extra_args=None):
    if extra_args is None:
        extra_args = []

    if "--accelerator" not in extra_args:
        # Tests run with or without a GPU and LP installed; pin the old (CUDA) behavior.
        extra_args = ["--accelerator", "gpu", *extra_args]
    cmd = [sys.executable, wrapper_path, "--fake", model_dir, "dummy_video.mp4"] + extra_args

    result = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True
    )
    return result

def test_normal_model_flag(tmp_path, wrapper_paths):
    model_dir = create_model_dir(tmp_path, "normal_model", "heatmap")
    result = run_wrapper(wrapper_paths["wrapper"], model_dir)
    assert "--batch_size 96" in result.stdout
    assert result.returncode == 0

def test_oom_retry_logic_with_context(tmp_path, wrapper_paths):
    model_dir = create_model_dir(tmp_path, "context_model_oom", "heatmap_mhcrnn")
    result = run_wrapper(wrapper_paths["wrapper"], model_dir, ["--initial_batch_size", "16"])

    assert "Detected out of memory with batch size 16" in result.stdout
    assert "Retrying with batch size 8" in result.stdout
    assert "Success with batch size 8" in result.stdout
    assert "--batch_size 16" in result.stdout
    assert "--batch_size 8" in result.stdout

def test_non_oom_error_stops_retry(tmp_path, wrapper_paths):
    model_dir = create_model_dir(tmp_path, "normal_model", "heatmap")
    result = run_wrapper(wrapper_paths["wrapper"], model_dir, ["--initial_batch_size", "7"])

    assert "Error: Some other critical failure." in result.stdout
    assert "Command failed with return code 1 (not an OOM error)" in result.stdout
    assert result.returncode == 1

def test_caching_logic(tmp_path, wrapper_paths, cache_file):
    model_dir = create_model_dir(tmp_path, "cache_model", "heatmap", backbone="resnet18")

    # First run: start with 16, it fails (fake_predict OOMs > 8), retries with 8, succeeds.
    result = run_wrapper(wrapper_paths["wrapper"], model_dir, ["--initial_batch_size", "16"])
    assert "Success with batch size 8" in result.stdout

    # Check if cache file exists and has the value
    cache = json.loads(cache_file.read_text())
    assert 8 in cache.values()

    # Second run: should use cached value 8 without retry
    result2 = run_wrapper(wrapper_paths["wrapper"], model_dir)
    assert "Using cached batch size 8" in result2.stdout
    assert "Success with batch size 8" in result2.stdout
    assert "Retrying" not in result2.stdout

    # Third run: different backbone, should NOT use the cached value for resnet18
    model_dir_2 = create_model_dir(tmp_path, "other_model", "heatmap", backbone="resnet34")
    result3 = run_wrapper(wrapper_paths["wrapper"], model_dir_2, ["--initial_batch_size", "8"])
    assert "Using cached batch size" not in result3.stdout


# --- Without CUDA (#224) ---------------------------------------------------------

def create_multiview_model_dir(tmp_path, name, n_views, backbone="vits_dino"):
    model_dir = tmp_path / name
    model_dir.mkdir()
    views = ", ".join(f"view{i}" for i in range(n_views))
    (model_dir / "config.yaml").write_text(
        f"data:\n  view_names: [{views}]\n"
        f"model:\n  model_type: heatmap_multiview_transformer\n  backbone: {backbone}\n"
    )
    return str(model_dir)


def test_cpu_memory_error_retries_with_a_smaller_batch(tmp_path, wrapper_paths):
    model_dir = create_model_dir(tmp_path, "cpu_model", "heatmap")
    result = run_wrapper(
        wrapper_paths["wrapper"], model_dir,
        ["--accelerator", "cpu", "--initial_batch_size", "16", "--oom_kind", "cpu"],
    )
    assert "--batch_size 16" in result.stdout
    assert "Retrying with batch size 8" in result.stdout
    assert "Success with batch size 8" in result.stdout
    assert result.returncode == 0


@pytest.mark.skipif(sys.platform == "win32", reason="SIGKILL is POSIX-only")
def test_killed_by_the_os_retries_with_a_smaller_batch(tmp_path, wrapper_paths):
    """Linux's OOM killer and macOS end a process that runs out of memory with SIGKILL."""
    model_dir = create_model_dir(tmp_path, "killed_model", "heatmap")
    result = run_wrapper(
        wrapper_paths["wrapper"], model_dir,
        ["--accelerator", "cpu", "--initial_batch_size", "16", "--oom_kind", "killed"],
    )
    assert "Retrying with batch size 8" in result.stdout
    assert "Success with batch size 8" in result.stdout
    assert result.returncode == 0


@pytest.mark.parametrize("n_views", [1, 6])
def test_without_cuda_starts_at_8_frames_whatever_the_view_count(tmp_path, wrapper_paths, n_views):
    model_dir = create_multiview_model_dir(tmp_path, f"views{n_views}", n_views)
    result = run_wrapper(wrapper_paths["wrapper"], model_dir, ["--accelerator", "cpu"])
    assert "--- Running prediction with batch size 8 ---" in result.stdout.splitlines()
    assert "Retrying" not in result.stdout
    assert result.returncode == 0


def test_cached_size_is_per_model_and_device(tmp_path, wrapper_paths):
    first = create_model_dir(tmp_path, "first", "heatmap", backbone="vits_dino")
    result = run_wrapper(
        wrapper_paths["wrapper"], first, ["--accelerator", "gpu", "--initial_batch_size", "4"]
    )
    assert "Success with batch size 4" in result.stdout

    # Another model with the same backbone and views: not reused.
    second = create_model_dir(tmp_path, "second", "heatmap", backbone="vits_dino")
    result = run_wrapper(wrapper_paths["wrapper"], second, ["--accelerator", "gpu"])
    assert "Using cached batch size" not in result.stdout

    # The same model without CUDA: not reused.
    result = run_wrapper(wrapper_paths["wrapper"], first, ["--accelerator", "cpu"])
    assert "Using cached batch size" not in result.stdout

    # The same model with CUDA again: reused.
    result = run_wrapper(wrapper_paths["wrapper"], first, ["--accelerator", "gpu"])
    assert "Using cached batch size 4" in result.stdout


@pytest.mark.parametrize("backbone", ["vitb_dinov3", "vits_dinov3"])
def test_vit_on_gpu_starts_at_32_and_a_typed_size_is_used_as_typed(tmp_path, wrapper_paths, backbone):
    model_dir = create_model_dir(tmp_path, "big", "heatmap", backbone=backbone)
    result = run_wrapper(wrapper_paths["wrapper"], model_dir, ["--accelerator", "gpu"])
    assert "--- Running prediction with batch size 32 ---" in result.stdout.splitlines()

    result = run_wrapper(
        wrapper_paths["wrapper"], model_dir, ["--accelerator", "gpu", "--initial_batch_size", "64"]
    )
    assert "--- Running prediction with batch size 64 ---" in result.stdout.splitlines()


def test_a_vit_detector_starts_a_convnet_pose_model_at_32_on_gpu(tmp_path, wrapper_paths):
    """With --detector LP runs both models together, with one --batch_size."""
    pose = create_model_dir(tmp_path, "pose", "heatmap", backbone="resnet50")
    det = create_model_dir(tmp_path, "det", "heatmap", backbone="vitb_dinov3")
    result = run_wrapper(
        wrapper_paths["wrapper"], pose, ["--accelerator", "gpu", "--detector", det]
    )
    assert "--- Running prediction with batch size 32 ---" in result.stdout.splitlines()


def test_a_published_vit_model_starts_at_32_on_the_gpu_from_lps_config(
    tmp_path, wrapper_paths, cache_file, published_model_in_hf_cache
):
    """Mighty Mouse runs by name, with no folder: its backbone comes from LP's own
    config.yaml in the download cache, and what worked is kept under its name."""
    published_model_in_hf_cache("mightymouse-v14-base", "vitb_dinov3")
    result = run_wrapper(wrapper_paths["wrapper"], "mightymouse-v14-base", ["--accelerator", "gpu"])
    assert "--- Running prediction with batch size 32 ---" in result.stdout.splitlines()
    # The fake runs out of memory above 8: what worked is kept under the name.
    assert json.loads(cache_file.read_text()) == {"gpu:published:mightymouse-v14-base": 8}


def test_a_relative_model_folder_run_by_hand_is_not_a_published_name(
    tmp_path, wrapper_paths, cache_file, published_model_in_hf_cache
):
    """Only the app passes bare names, for published models; a folder given relative to
    where the wrapper runs stays a folder (no lookup on huggingface.co)."""
    published_model_in_hf_cache("mymodel", "vitb_dinov3")  # would say ViT if asked
    create_model_dir(tmp_path, "mymodel", "heatmap", backbone="resnet50")
    result = subprocess.run(
        [sys.executable, wrapper_paths["wrapper"], "--fake", "mymodel", "v.mp4", "--accelerator", "gpu"],
        cwd=tmp_path, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    assert "--- Running prediction with batch size 96 ---" in result.stdout.splitlines()
    assert list(json.loads(cache_file.read_text())) == [f"gpu:{(tmp_path / 'mymodel').resolve()}"]
