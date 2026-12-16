"""Fake litpose predict script used in tests to simulate OOM and other failure modes."""

from __future__ import annotations

import argparse
import os
import signal
import sys


def main() -> None:
    """Parse litpose predict-style args and exit with OOM or success based on batch size."""
    # Setup parser to handle litpose predict-like arguments
    parser = argparse.ArgumentParser(description="Fake litpose predict for testing OOM handling.")
    parser.add_argument("model_dir", help="Path to the model directory")
    parser.add_argument("video_paths", nargs="*", help="Paths to video files")
    parser.add_argument("--skip_viz", action="store_true", help="Skip visualization")
    parser.add_argument("--batch_size", type=int, default=64)
    parser.add_argument(
        "--oom_kind", choices=["cuda", "cpu", "killed"], default="cuda",
        help="How running out of memory shows: CUDA error, CPU allocator error, or SIGKILL",
    )

    args, unknown = parser.parse_known_args()
    batch_size = args.batch_size

    print(f"DEBUG: fake_predict.py called with batch_size={batch_size}")

    # Simulate other errors
    if batch_size == 7:
        print("Error: Some other critical failure.")
        sys.exit(1)

    # Simulate CUDA OOM if batch size is too large
    if batch_size > 8 and args.oom_kind == "cpu":
        print("RuntimeError: [enforce fail at alloc_cpu.cpp:117] data. DefaultCPUAllocator: can't allocate memory: you tried to allocate 3221225472 bytes. Error code 12 (Cannot allocate memory)")
        sys.exit(1)
    if batch_size > 8 and args.oom_kind == "killed":
        sys.stdout.flush()
        os.kill(os.getpid(), signal.SIGKILL)
    if batch_size > 8:
        print("Error: CUDA out of memory. Tried to allocate 2.45 GiB (GPU 0; 8.00 GiB total capacity; 5.67 GiB already allocated; 1.23 GiB free; 5.70 GiB reserved in total by PyTorch)")
        sys.exit(1)
    else:
        print(f"Success! Prediction completed with batch size {batch_size}.")
        sys.exit(0)

if __name__ == "__main__":
    main()
