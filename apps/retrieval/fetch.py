"""Download pinned Qwen3 models into the isolated inference environment."""

import hashlib
import os
from pathlib import Path

from huggingface_hub import snapshot_download

WEIGHTS = {
    "Embedding": (
        "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3",
        "0437e45c94563b09e13cb7a64478fc406947a93cb34a7e05870fc8dcd48e23fd",
    ),
    "Reranker": (
        "e61197ed45024b0ed8a2d74b80b4d909f1255473",
        "27cd75a405b9c1b46b59abfd88aaa209e6fed2a1972cde9b70e7659537c5e65b",
    ),
}


def verify(path, expected):
    with (path / "model.safetensors").open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError("Model checksum mismatch")


if __name__ == "__main__":
    for name, (commit, digest) in WEIGHTS.items():
        target = Path(os.environ["DAP_QWEN_ROOT"]) / name
        snapshot_download(
            f"Qwen/Qwen3-{name}-0.6B",
            revision=commit,
            local_dir=target,
            allow_patterns=["model.safetensors", "tokenizer.json", "config.json", "tokenizer_config.json"],
        )
        verify(target, digest)
