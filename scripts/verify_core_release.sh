#!/usr/bin/env bash
# Rebuild from the exact shared source without touching either checkout.
set -euo pipefail
cd "$(dirname "$0")/.."
repo=${1:-../deep_agent_runtime}
rev=1780bc10a50d2b85b7cdd8aa528fda6f10cc7464
build=$(mktemp -d)
trap 'rm -rf -- "$build"' EXIT
git -C "$repo" archive "$rev" agent LICENSE packages/core pyproject.toml README.md | tar -x -C "$build"
uv build "$build/packages/core" -o "$build/dist"
uv build "$build" -o "$build/dist"
cmp vendor/deep_agent_core-0.4.1-py3-none-any.whl "$build"/dist/deep_agent_core-*.whl
python3 - "$build/dist" <<'PY'
from pathlib import Path
import sys
from zipfile import ZipFile

folder = Path(sys.argv[1])
with ZipFile(next(folder.glob("deep_agent_core-*.whl"))) as core, ZipFile(next(folder.glob("deep_agent_cli-*.whl"))) as cli:
    assert not set(cli.namelist()).intersection(core.namelist())
    assert "agent/cli/main.py" in cli.namelist()
    assert "agent/runtime/runner.py" in core.namelist()
    for path in core.namelist():
        if path.startswith("agent/"):
            assert core.read(path) == (folder.parent / path).read_bytes(), path
PY
