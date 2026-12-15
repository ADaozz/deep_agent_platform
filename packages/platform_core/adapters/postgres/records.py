"""Build domain records from named Postgres columns. Conversions belong beside each query."""

from collections.abc import Mapping
from dataclasses import fields
from functools import cache
from typing import Any


@cache
def _columns(model: type) -> tuple[str, ...]:
    return tuple(f.name for f in fields(model) if f.init)


def record[T](model: type[T], row: Mapping[str, Any], /, **overrides: Any) -> T:
    """Ignore joined columns and keep dataclass defaults for omitted fields."""
    values = {key: row[key] for key in _columns(model) if key in row}
    values.update(overrides)
    return model(**values)
