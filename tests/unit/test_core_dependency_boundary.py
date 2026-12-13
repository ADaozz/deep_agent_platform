"""Check imports, the resolved environment and the exact Core release artifact."""

from __future__ import annotations

import ast
import tomllib
from importlib.metadata import distribution
from pathlib import Path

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
    source = package["source"]
    rel_path = source.get("editable") or source.get("path")
    assert rel_path, f"Expected local editable/path source for deep-agent-core, got: {source}"
    core_root = ROOT / rel_path
    assert core_root.is_dir(), f"Core source directory missing: {core_root}"
    assert (core_root / "agent" / "runtime" / "runner.py").is_file()
    assert (core_root / "LICENSE").is_file()
    for py_file in (core_root / "agent").rglob("*.py"):
        rel = py_file.relative_to(core_root).as_posix()
        assert not rel.startswith(("agent/cli/", "agent/companion/", "agent/config.example.yaml"))
        assert rel.removesuffix(".py").replace("/", ".") not in FORBIDDEN_MODULES
        assert not _imported_roots(py_file), f"{rel} imports forbidden CLI/TUI module"
    core = distribution("deep-agent-core")
    assert core.version == package["version"]


def test_core_has_zero_platform_imports_and_application_has_zero_raw_sql_imports() -> None:
    core_dir = ROOT / "packages" / "deep_agent_core" / "agent"
    core_violations: list[str] = []
    for py_file in core_dir.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            mods = (
                [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else ([node.module] if isinstance(node, ast.ImportFrom) and node.module else [])
            )
            for mod in mods:
                if mod.startswith(("packages.", "apps.")):
                    core_violations.append(f"{py_file.relative_to(ROOT)} imports {mod}")
    assert not core_violations, "Core must never depend on platform packages:\n" + "\n".join(core_violations)

    app_dir = ROOT / "packages" / "platform_core" / "application"
    sql_violations: list[str] = []
    for py_file in app_dir.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            mods = (
                [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else ([node.module] if isinstance(node, ast.ImportFrom) and node.module else [])
            )
            for mod in mods:
                if mod.split(".")[0] in {"sqlalchemy", "psycopg"}:
                    sql_violations.append(f"{py_file.relative_to(ROOT)} imports {mod}")
    assert not sql_violations, "Application layer must not embed raw SQLAlchemy/psycopg queries:\n" + "\n".join(
        sql_violations
    )
