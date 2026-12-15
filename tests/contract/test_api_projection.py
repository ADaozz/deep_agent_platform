"""Public views are independent of private fields added to the records."""

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum
from types import MappingProxyType

import pytest


def test_wire_fields_selects_only_declared_values_and_preserves_optional_timestamps():
    from apps.api.views import public_fields

    class State(Enum):
        LIVE = "live"

    @dataclass
    class Config:
        name = "test"
        metadata = MappingProxyType({"enabled": True})
        state = State.LIVE
        tags = ("one", "two")
        published = datetime(2026, 7, 1, tzinfo=UTC)
        expired = None
        secret = "do not expose"

    assert public_fields(Config(), "name metadata state tags published expired", count=2) == {
        "name": "test", "metadata": {"enabled": True}, "state": "live", "tags": ["one", "two"],
        "published": "2026-07-01T00:00:00+00:00", "expired": None, "count": 2,
    }
    with pytest.raises(AttributeError):
        public_fields(Config(), "name missing")


def test_router_views_only_use_static_field_names():
    import ast
    from pathlib import Path

    routers = Path(__file__).resolve().parents[2] / "apps/api/routers"
    for path in routers.rglob("*.py"):
        tree = ast.parse(path.read_text())
        for call in ast.walk(tree):
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "public_fields":
                fields = call.args[1]
                assert isinstance(fields, ast.Constant) and isinstance(fields.value, str), (path.name, call.lineno)
                names = fields.value.split() + [kw.arg for kw in call.keywords]
                assert len(set(names)) == len(names)
                assert all(key.isidentifier() and not key.startswith("_") for key in names)


def test_completion_telemetry_ignores_malformed_or_unavailable_values():
    from packages.platform_core.domain.run_trace import completion_metrics

    assert completion_metrics(None) == {}
    assert completion_metrics({"duration_ms": float("inf"), "usage": "malformed"}) == {}
    assert completion_metrics({"duration_ms": True, "usage": None}) == {}
    assert completion_metrics({"duration_ms": 0, "usage": {}}) == {"duration_ms": 0, "usage": {}}
    assert completion_metrics({"duration_ms": -1, "usage": {"in": 42}}, elapsed_ms=155.3) == {
        "duration_ms": 155, "usage": {"in": 42}
    }
    assert completion_metrics({}, elapsed_ms=-4) == {"duration_ms": 0}
