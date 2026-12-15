"""Wrapper around litpose predict that retries with a smaller batch size when it runs
out of memory: a CUDA or CPU allocation error, or the OS killing it (#224).

The batch size goes in LP's ``--batch_size``, which LP accepts with ``--detector``
(``--overrides`` it refuses there).
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys

# Batch size that last worked, per device, backbone, context flag and view count. Tests point
# LITPOSE_PREDICT_BATCH_SIZE_CACHE at their own file so real runs don't affect them.
CACHE_FILE = (
    os.environ.get("LITPOSE_PREDICT_BATCH_SIZE_CACHE")
    or "/tmp/litpose_predict_batch_size_cache.json"
)

def load_cache() -> dict:
    """Load the batch-size cache from disk, returning an empty dict on any error."""
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE) as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

def save_to_cache(key: str, value: int) -> None:
    """Persist a key/value pair to the batch-size cache on disk."""
    cache = load_cache()
    cache[key] = value
    try:
        with open(CACHE_FILE, "w") as f:
            json.dump(cache, f)
    except Exception as e:
        print(f"Warning: Could not save cache to {CACHE_FILE}: {e}")

# Default when there is a GPU: LP's own config default for predict.sequence_length.
GPU_START_BATCH_SIZE = 96

# What litpose predict prints when an allocation fails: CUDA, then CPU (PyTorch's
# allocator on Linux/macOS and on Windows, then Python's own MemoryError).
OOM_MARKERS = (
    "CUDA out of memory",
    "DefaultCPUAllocator: can't allocate memory",
    "DefaultCPUAllocator: not enough memory",
    "MemoryError",
)


def detect_accelerator() -> str:
    """'gpu' or 'cpu', as LP picks it for inference (CUDA only; macOS runs on CPU)."""
    try:
        from lightning_pose.utils.device import get_accelerator
        return get_accelerator()
    except ImportError:
        pass
    try:
        import torch
        return "gpu" if torch.cuda.is_available() else "cpu"
    except ImportError:
        return "cpu"


def start_batch_size(accelerator: str, n_views: int, config_value: int | None) -> int:
    """Frames per batch to try first when nothing is cached."""
    return GPU_START_BATCH_SIZE


def _killed_by_os(ret_code: int) -> bool:
    """Linux's OOM killer and macOS end a process that runs out of memory with SIGKILL."""
    sigkill = getattr(signal, "SIGKILL", None)
    return sigkill is not None and ret_code == -sigkill


def main() -> None:
    """Run litpose predict, halving the batch size and retrying on out-of-memory until success."""
    # Use parse_known_args to separate wrapper-specific args from litpose args
    parser = argparse.ArgumentParser(description="Wrapper for litpose predict to handle out of memory.")
    parser.add_argument("--fake", action="store_true", help="Use fake_predict.py instead of litpose")
    parser.add_argument("--initial_batch_size", type=int, help="Initial batch size")
    parser.add_argument(
        "--accelerator", choices=["gpu", "cpu"],
        help="Skip detecting the device (for tests)",
    )

    # The rest of the arguments will be passed to litpose predict
    args, litpose_args = parser.parse_known_args()

    fake = args.fake

    # Identify model_dir to determine the cache key
    model_dir_path = None
    for arg in litpose_args:
        if not arg.startswith("-"):
            model_dir_path = arg
            break

    backbone = "unknown"
    is_context = False
    n_views = 1
    config_value = None

    if model_dir_path:
        config_path = os.path.join(model_dir_path, "config.yaml")
        if os.path.exists(config_path):
            try:
                import yaml
                with open(config_path) as f:
                    config = yaml.safe_load(f)

                # Check for backbone
                backbone = config.get("model", {}).get("backbone", "unknown")

                # Check for context model
                model_type = config.get("model", {}).get("model_type", "")
                if isinstance(model_type, str) and model_type.endswith("_mhcrnn"):
                    is_context = True
                    print("--- Detected context model ---")

                n_views = max(1, len((config.get("data") or {}).get("view_names") or []))
                predict = ((config.get("dali") or {}).get("context" if is_context else "base") or {}).get("predict") or {}
                config_value = predict.get("sequence_length")
            except ImportError:
                print("Warning: 'yaml' module not found; batch sizes are cached as 'unknown'.")
            except Exception as e:
                print(f"Warning: Could not read config.yaml at {config_path}: {e}")

    accelerator = args.accelerator or detect_accelerator()
    cache_key = f"{accelerator}_{backbone}_context_{is_context}_views_{n_views}"

    # Starting batch size
    if args.initial_batch_size is not None:
        batch_size = args.initial_batch_size
    else:
        cache = load_cache()
        if cache_key in cache:
            batch_size = cache[cache_key]
            print(f"--- Using cached batch size {batch_size} for {cache_key} ---")
        else:
            batch_size = start_batch_size(accelerator, n_views, config_value)
            if accelerator == "cpu":
                print(f"--- No CUDA GPU: starting with batch size {batch_size} ---")

    while batch_size >= 1:
        # Construct the command
        if fake:
            fake_path = os.path.join(os.path.dirname(__file__), "fake_predict.py")
            cmd = [sys.executable, fake_path]
        else:
            cmd = ["litpose", "predict"]

        # Add litpose-specific arguments
        cmd.extend(litpose_args)

        cmd += ["--batch_size", str(batch_size)]

        print(f"--- Running prediction with batch size {batch_size} ---")
        print(f"Command: {' '.join(cmd)}")

        # Execute and capture output
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )

        output_log = []
        oom_detected = False

        for line in iter(process.stdout.readline, ''):
            print(line, end="", flush=True)
            output_log.append(line)
            if any(marker in line for marker in OOM_MARKERS):
                oom_detected = True

        process.wait()
        ret_code = process.returncode

        if ret_code == 0:
            print(f"--- Success with batch size {batch_size} ---")
            save_to_cache(cache_key, batch_size)
            sys.exit(0)

        if _killed_by_os(ret_code):
            print(f"\n!!! Prediction was killed by the system with batch size {batch_size}, "
                  "most likely for lack of memory !!!")
            oom_detected = True
        elif oom_detected:
            print(f"\n!!! Detected out of memory with batch size {batch_size} !!!")

        if oom_detected:
            batch_size //= 2
            if batch_size < 1:
                print("Error: Batch size reduced to 0, still failing.")
                sys.exit(ret_code)
            print(f"--- Retrying with batch size {batch_size} ---\n")
            continue
        else:
            print(f"--- Command failed with return code {ret_code} (not an OOM error) ---")
            sys.exit(ret_code)

    print("Error: Could not complete prediction even with minimum batch size.")
    sys.exit(1)

if __name__ == "__main__":
    main()
