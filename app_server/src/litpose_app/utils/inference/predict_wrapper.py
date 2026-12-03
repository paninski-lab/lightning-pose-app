"""Wrapper around litpose predict that retries with a smaller batch size on CUDA OOM.

The batch size goes in LP's ``--batch_size`` (LP 2.4.0+), which sets the video sequence
length for base and context models; LP refuses ``--overrides`` together with
``--detector`` (crop and zoom). Older LP takes it as
``--overrides dali.<base|context>.predict.sequence_length=B``. The app passes the
installed LP version as ``--lp_version``; unknown means 2.4.0+.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

CACHE_FILE = "/tmp/litpose_predict_batch_size_cache.json"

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

def batch_args(batch_size: int, is_context: bool, lp_version: str | None) -> list[str]:
    """The arguments that set the prediction batch size on this LP version."""
    m = re.match(r"(\d+)\.(\d+)", lp_version or "")
    if m and (int(m.group(1)), int(m.group(2))) < (2, 4):
        kind = "context" if is_context else "base"
        return ["--overrides", f"dali.{kind}.predict.sequence_length={batch_size}"]
    return ["--batch_size", str(batch_size)]


def main() -> None:
    """Run litpose predict, halving the batch size and retrying on CUDA OOM until success."""
    # Use parse_known_args to separate wrapper-specific args from litpose args
    parser = argparse.ArgumentParser(description="Wrapper for litpose predict to handle CUDA OOM.")
    parser.add_argument("--fake", action="store_true", help="Use fake_predict.py instead of litpose")
    parser.add_argument("--initial_batch_size", type=int, help="Initial batch size")
    parser.add_argument("--lp_version", help="Installed lightning-pose version (picks the batch-size flag)")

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
            except ImportError:
                print("Warning: 'yaml' module not found; batch sizes are cached as 'unknown'.")
            except Exception as e:
                print(f"Warning: Could not read config.yaml at {config_path}: {e}")

    cache_key = f"{backbone}_context_{is_context}"

    # Starting batch size
    if args.initial_batch_size is not None:
        batch_size = args.initial_batch_size
    else:
        cache = load_cache()
        if cache_key in cache:
            batch_size = cache[cache_key]
            print(f"--- Using cached batch size {batch_size} for {cache_key} ---")
        else:
            batch_size = 96

    while batch_size >= 1:
        # Construct the command
        if fake:
            fake_path = os.path.join(os.path.dirname(__file__), "fake_predict.py")
            cmd = [sys.executable, fake_path]
        else:
            cmd = ["litpose", "predict"]

        # Add litpose-specific arguments
        cmd.extend(litpose_args)

        cmd += batch_args(batch_size, is_context, args.lp_version)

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
            if "CUDA out of memory" in line:
                oom_detected = True

        process.wait()
        ret_code = process.returncode

        if ret_code == 0:
            print(f"--- Success with batch size {batch_size} ---")
            save_to_cache(cache_key, batch_size)
            sys.exit(0)

        if oom_detected:
            print(f"\n!!! Detected CUDA out of memory with batch size {batch_size} !!!")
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
