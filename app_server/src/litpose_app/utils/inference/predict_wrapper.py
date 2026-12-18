"""Wrapper around litpose predict that retries with a smaller batch size when it runs
out of memory: a CUDA or CPU allocation error, or the OS killing it (#224).

The batch size goes in LP's ``--batch_size``, which LP accepts with ``--detector``
(``--overrides`` it refuses there).
"""

from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys

from litpose_app.utils.litpose_cli import litpose_executable
from litpose_app.utils.predict_batch import (
    automatic_batch_size,
    cached_batch_size,
    detect_accelerator,
    save_batch_size,
)

# What litpose predict prints when an allocation fails: CUDA, then CPU (PyTorch's
# allocator on Linux/macOS and on Windows, then Python's own MemoryError).
OOM_MARKERS = (
    "CUDA out of memory",
    "DefaultCPUAllocator: can't allocate memory",
    "DefaultCPUAllocator: not enough memory",
    "MemoryError",
)


def detector_arg(litpose_args: list[str]) -> str | None:
    """The crop-and-zoom detector dir given to litpose predict with --detector, if any."""
    for i, arg in enumerate(litpose_args):
        if arg == "--detector" and i + 1 < len(litpose_args):
            return litpose_args[i + 1]
        if arg.startswith("--detector="):
            return arg.split("=", 1)[1]
    return None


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
        help="The device, as the server detected it. Without it the wrapper asks LP "
        "itself, which imports torch (for running the wrapper by hand).",
    )

    # The rest of the arguments will be passed to litpose predict
    args, litpose_args = parser.parse_known_args()

    fake = args.fake

    # The model dir is the first positional litpose argument; the cache is per model.
    model_dir_path = next((arg for arg in litpose_args if not arg.startswith("-")), None)
    # A folder given relative to where the wrapper runs (by hand) is a folder, not a
    # published name: make it absolute for the batch-size cache. LP gets the args as given.
    if model_dir_path and os.path.isdir(model_dir_path):
        model_dir_path = os.path.abspath(model_dir_path)
    detector_dir = detector_arg(litpose_args)
    accelerator = args.accelerator or detect_accelerator()

    if args.initial_batch_size is not None:
        batch_size = args.initial_batch_size
    else:
        batch_size = automatic_batch_size(
            accelerator, model_dir_path or "", detector_dir, fetch_published=True
        )
        if accelerator != "gpu":
            print(f"--- No CUDA GPU: starting with batch size {batch_size} ---")
        elif model_dir_path and cached_batch_size(accelerator, model_dir_path) == batch_size:
            print(f"--- Using cached batch size {batch_size} for this model ---")

    while batch_size >= 1:
        # Construct the command
        if fake:
            fake_path = os.path.join(os.path.dirname(__file__), "fake_predict.py")
            cmd = [sys.executable, fake_path]
        else:
            cmd = [litpose_executable(), "predict"]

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
            if model_dir_path:
                save_batch_size(accelerator, model_dir_path, batch_size)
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
