"""Enforce inward source dependencies, including function-local imports."""

import ast
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[2] / "packages/platform_core"


def imports(path):
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.ImportFrom):
            yield node.module or ""
        elif isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)


@pytest.mark.parametrize("layer", ["domain", "application"])
def test_business_code_does_not_import_implementations(layer):
    forbidden = ("packages.platform_core.adapters", "packages.runtime_adapter", "apps.", "sqlalchemy", "redis", "boto3")
    if layer == "domain":
        forbidden += ("packages.platform_core.application", "agent.", "fastapi", "langchain", "langgraph")
    violations = [
        (path.name, name)
        for path in sorted((CORE / layer).rglob("*.py"))
        for name in imports(path)
        if name.startswith(forbidden)
    ]
    assert not violations


def test_http_handlers_use_services_and_ports():
    routers = CORE.parents[1] / "apps/api/routers"
    violations = []
    for path in sorted(routers.glob("*.py")):
        for name in imports(path):
            if name.startswith(("packages.platform_core.adapters", "sqlalchemy", "openpyxl", "redis")):
                violations.append((path.name, name))
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Attribute) and node.attr in {"_repo", "tenant_transaction", "unscoped_transaction"}:
                violations.append((path.name, node.attr))
    assert not violations
