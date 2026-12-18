"""How many frames litpose predict reads at a time ("Frames at a time" in Run inference).

The value goes to LP's ``--batch_size``. Without CUDA, LP runs on the CPU (macOS too),
where its config default (96) can exhaust memory (#224), so the app starts at 8 there.
With CUDA it starts at what last worked for that model on this machine, else 96.
``predict_wrapper.py`` halves it on a memory error and saves what worked here.

A ViT backbone (any size) on the GPU starts at 32, and a remembered size above 32 is not
used for it (Q-36, D-37). On a 12 GB RTX 4070 under WSL2, 994 frames: ViT-B DINOv3 took
12 min 22 s at 64 against 12 s at 32; ViT-S DINOv3 took 41 s at 96 against 7 s at 32.
A full card under WSL2 and Windows spills into system memory instead of raising "CUDA
out of memory", so the run crawls, never halves, and its size used to be saved as one
that works.

A model LP publishes (Mighty Mouse) runs by its name, with no project config.yaml: its
backbone comes from LP's own config.yaml in the Hugging Face download cache, and what
worked is kept under its name.

Standard library only at import: predict_wrapper.py runs it as a plain script.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

CPU_START_BATCH_SIZE = 8
# LP's config default for predict.sequence_length.
GPU_START_BATCH_SIZE = 96
VIT_GPU_BATCH_SIZE = 32
# Where LP's hub downloads published models from (``lightning_pose.models.hub.HF_ORG``;
# importing that loads torch, which the server never does).
LP_HF_ORG = "paninski-lab"


def is_published_name(model: str | Path) -> bool:
    """A model LP publishes, given by name (``mightymouse-v14-base``). The app passes a
    project model as an absolute folder path, so a bare name is never one, whatever
    folders the working folder holds."""
    return isinstance(model, str) and bool(model) and "/" not in model and os.sep not in model


def _published_config(name: str, fetch: bool) -> Path | None:
    """LP's config.yaml for a published model from the download cache; with ``fetch``,
    downloaded first if it isn't there (a small file LP would download anyway)."""
    try:
        import huggingface_hub

        repo = f"{LP_HF_ORG}/{name}"
        cached = huggingface_hub.try_to_load_from_cache(repo, "config.yaml")
        if isinstance(cached, str):
            return Path(cached)
        if fetch:
            return Path(huggingface_hub.hf_hub_download(repo, "config.yaml"))
    except Exception as e:
        if fetch:
            print(f"Warning: could not read the config of {name}: {e}")
    return None


def is_vit_backbone(backbone: str | None) -> bool:
    """A vision-transformer backbone. LP names every one ``vit<size>_...`` (its
    ALLOWED_TRANSFORMER_BACKBONES: vits_dinov3, vitb_sam2, vitt_sam2, ...); its convnets
    are resnet*/efficientnet*. Read from the name so the server need not import LP."""
    return isinstance(backbone, str) and backbone.startswith("vit")


def model_backbone(model_dir: str | Path, fetch_published: bool = False) -> str | None:
    """``model.backbone`` from the model's config.yaml (LP's own, for a published name),
    or None if it can't be read."""
    try:
        import yaml

        if is_published_name(model_dir):
            path = _published_config(str(model_dir), fetch_published)
            if path is None:
                return None
        else:
            path = Path(model_dir) / "config.yaml"
        config = yaml.safe_load(path.read_text()) or {}
        return (config.get("model") or {}).get("backbone")
    except Exception:
        return None


def cache_file() -> Path:
    """Where the sizes that worked are kept. Tests set LITPOSE_PREDICT_BATCH_SIZE_CACHE."""
    return Path(
        os.environ.get("LITPOSE_PREDICT_BATCH_SIZE_CACHE")
        or "/tmp/litpose_predict_batch_size_cache.json"
    )


def _load() -> dict:
    try:
        data = json.loads(cache_file().read_text())
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _key(accelerator: str, model_dir: str | Path) -> str:
    if is_published_name(model_dir):
        return f"{accelerator}:published:{model_dir}"
    return f"{accelerator}:{os.path.realpath(model_dir)}"


def cached_batch_size(accelerator: str, model_dir: str | Path) -> int | None:
    """The size that last worked for this model on this device, if any."""
    value = _load().get(_key(accelerator, model_dir))
    return value if isinstance(value, int) and value >= 1 else None


def save_batch_size(accelerator: str, model_dir: str | Path, value: int) -> None:
    """Remember that ``value`` worked for this model on this device."""
    cache = _load()
    cache[_key(accelerator, model_dir)] = value
    try:
        cache_file().write_text(json.dumps(cache))
    except Exception as e:
        print(f"Warning: Could not save batch size cache to {cache_file()}: {e}")


def automatic_batch_size(
    accelerator: str,
    model_dir: str | Path,
    detector_dir: str | Path | None = None,
    fetch_published: bool = False,
    vit_if_unknown: bool = False,
) -> int:
    """The starting size when the user does not give one. With a crop-and-zoom detector,
    LP runs it and the pose model together with one --batch_size, so either being a
    ViT counts. ``fetch_published``: download a published model's config.yaml if it
    isn't cached yet (the wrapper does; the server answers from the cache only).
    ``vit_if_unknown``: the model's backbone is known to be a ViT if its config can't be
    read (the server's prefill for a pre-trained model not downloaded here yet)."""
    if accelerator != "gpu":
        return CPU_START_BATCH_SIZE
    cached = cached_batch_size(accelerator, model_dir)
    dirs = [model_dir] if detector_dir is None else [model_dir, detector_dir]
    backbones = [model_backbone(d, fetch_published) for d in dirs]
    if vit_if_unknown and backbones[0] is None:
        backbones[0] = "vit (assumed)"
    if any(is_vit_backbone(b) for b in backbones):
        # Also caps sizes saved before this rule, or a large size the user typed once.
        return min(cached or VIT_GPU_BATCH_SIZE, VIT_GPU_BATCH_SIZE)
    return cached or GPU_START_BATCH_SIZE


def detect_accelerator() -> str:
    """'gpu' or 'cpu', as LP picks it (CUDA only; macOS runs on CPU). Imports torch."""
    try:
        from lightning_pose.utils.device import get_accelerator

        return get_accelerator()
    except ImportError:
        pass
    # Only for LP older than 2.4.2, which has no get_accelerator; the same rule as LP's.
    try:
        import torch

        return "gpu" if torch.cuda.is_available() else "cpu"
    except ImportError:
        return "cpu"
