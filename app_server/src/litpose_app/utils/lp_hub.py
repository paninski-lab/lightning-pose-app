"""Ask LP about its published models, in a process of its own.

Run as ``python lp_hub.py info`` or ``python lp_hub.py download <name>``. It prints one JSON
object on its last line. Importing LP's hub loads torch (several seconds, a lot of memory),
which the app server never does itself, so the server runs this as a separate process.

``info``: ``{"available": false}`` when the installed LP has no published models (older than
2.5.0); otherwise the fixed names LP publishes, whether each is already downloaded, and the
files and Hugging Face org that tell (``files``, ``hf_org``).
``download``: LP's ``hub.download``; prints ``{"path": ...}``.
On failure it prints ``{"error": "<type>: <first line of the message>"}`` and exits 1.
"""

from __future__ import annotations

import json
import sys


def _info() -> dict:
    try:
        from lightning_pose.models import checkpoint, hub
    except ImportError:
        return {"available": False}
    names = [n for n in hub.known_names() if hub.canonical_name(n) == n]
    # LP has no "is it downloaded?" yet (draft LP issue LP-4), so look in the Hugging Face
    # cache for the files LP needs, under the repo LP downloads from.
    from huggingface_hub import try_to_load_from_cache

    files = ["config.yaml", checkpoint.SAFETENSORS_NAME, checkpoint.BACKBONE_CONFIG_NAME]

    def cached(name: str) -> bool:
        repo = f"{hub.HF_ORG}/{name}"
        return all(isinstance(try_to_load_from_cache(repo, f), str) for f in files)

    # ``files`` and ``hf_org`` let the server look in the cache again later without LP.
    return {
        "available": True,
        "names": names,
        "cached": {n: cached(n) for n in names},
        "files": files,
        "hf_org": hub.HF_ORG,
    }


def _download(name: str) -> dict:
    from lightning_pose.models import hub

    return {"path": str(hub.download(name))}


def main() -> None:
    command = sys.argv[1]
    try:
        if command == "info":
            result = _info()
        elif command == "download":
            result = _download(sys.argv[2])
        else:
            raise ValueError(f"unknown command {command}")
    except Exception as e:
        first = next((line for line in str(e).splitlines() if line.strip()), "")
        print(json.dumps({"error": f"{type(e).__name__}: {first}".rstrip(": ")}), flush=True)
        raise SystemExit(1)
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
