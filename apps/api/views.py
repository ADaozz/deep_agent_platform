"""Explicit HTTP field lists. New domain attributes are private by default."""

from collections.abc import Mapping
from datetime import date
from enum import Enum
from functools import lru_cache
from typing import Any


@lru_cache(maxsize=128)
def _names(fields: str) -> list[str]:
    return fields.split()


def _value(value: Any) -> Any:
    if value is None or type(value) in (str, int, bool, float):
        return value
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, Mapping):
        return dict(value)
    return value


def public_fields(record: object, fields: str, /, **computed: Any) -> dict[str, Any]:
    """Only pass literal public field names. Nested records need their own projection."""
    result = {name: _value(getattr(record, name)) for name in _names(fields)}
    result.update(computed)
    return result
