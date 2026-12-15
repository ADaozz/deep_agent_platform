"""Measure real local SHA-256 snapshots, including cold, unchanged and one changed file."""

import argparse
import hashlib
import tempfile
from pathlib import Path
from statistics import median
from time import perf_counter

try:
    from packages.platform_core.adapters.workspace_files import WorkspaceFiles
except ModuleNotFoundError as exc:
    if exc.name != "packages.platform_core.adapters.workspace_files":
        raise
    from packages.platform_core.application.file_service import snapshot_workspace_files_hashes as snapshot
else:
    snapshot = WorkspaceFiles().snapshot


def run(root, files, mib, repeats):
    folder = root / "files"
    folder.mkdir()
    data = bytes(1024**2 * mib)
    digest = hashlib.sha256(data).hexdigest()
    expected = {}
    for i in range(files):
        path = folder / f"data-{i}"
        path.write_bytes(data)
        expected["files/" + path.name] = digest
    changed = folder / "note"
    for label, count in (("cold", 1), ("unchanged", repeats), ("note updated", repeats)):
        samples = []
        for i in range(count):
            if label == "note updated":
                body = f"revision {i}".encode()
                changed.write_bytes(body)
                expected["files/note"] = hashlib.sha256(body).hexdigest()
            started = perf_counter()
            hashes = snapshot(root)
            samples.append((perf_counter() - started) * 1000)
            assert hashes == expected
        print(f"{files} x {mib} MiB, {label}, n={count}: {median(samples):.4f} ms")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", type=int, default=8)
    parser.add_argument("--mib", type=int, default=8)
    parser.add_argument("--repeats", type=int, default=11)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp), args.files, args.mib, args.repeats)
