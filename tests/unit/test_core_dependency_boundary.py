"""Check imports, the resolved environment and the exact Core release artifact."""

from __future__ import annotations

import ast
import hashlib
import tomllib
from importlib.metadata import distribution
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
SCAN_ROOTS = (ROOT / "packages", ROOT / "apps" / "api", ROOT / "apps" / "agent_worker")

FORBIDDEN_MODULES = frozenset(
    {
        "agent.cli",
        "agent.companion",
        "agent.bootstrap.config",
        "agent.bootstrap.setup",
        "agent.sessions.store",
        "agent.sessions.sqlite_preview",
        "agent.version",
        "rich",
        "prompt_toolkit",
        "pygments",
        "PIL",
    }
)


def _imported_roots(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    roots: set[str] = set()
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            names = [node.module, *(f"{node.module}.{item.name}" for item in node.names)]
        elif isinstance(node, ast.Call) and node.args:
            func = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            arg = node.args[0]
            if func in ("import_module", "__import__") and isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                names = [arg.value]
        for name in names:
            roots.update(pkg for pkg in FORBIDDEN_MODULES if name == pkg or name.startswith(pkg + "."))
    return roots


def test_platform_runtime_has_no_cli_product_or_tui_imports() -> None:
    violations: list[str] = []
    for base in SCAN_ROOTS:
        for py_file in base.rglob("*.py"):
            for imported in _imported_roots(py_file):
                if imported in FORBIDDEN_MODULES:
                    violations.append(f"{py_file.relative_to(ROOT)} imports {imported}")
    assert not violations, "Platform runtime crossed the Core boundary:\n" + "\n".join(violations)


def test_distribution_boundary() -> None:
    locked = {p["name"]: p for p in tomllib.loads((ROOT / "uv.lock").read_text())["package"]}
    assert not {"deep-agent-cli", "prompt-toolkit", "langgraph-checkpoint-sqlite"}.intersection(locked)
    package = locked["deep-agent-core"]
    wheel = ROOT / package["source"]["path"]
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    assert package["wheels"][0]["hash"] == f"sha256:{digest}"
    with ZipFile(wheel) as archive:
        names = archive.namelist()
        assert "agent/runtime/runner.py" in names
        assert any(name.endswith("/licenses/LICENSE") for name in names)
        for name in names:
            assert not name.startswith(("agent/cli/", "agent/companion/", "agent/config.example.yaml"))
            assert not name.endswith("entry_points.txt")
            assert name.removesuffix(".py").replace("/", ".") not in FORBIDDEN_MODULES
    core = distribution("deep-agent-core")
    assert core.version == package["version"]
    for file in core.files or ():
        if file.suffix == ".py":
            assert not _imported_roots(file.locate()), file
