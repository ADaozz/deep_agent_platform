from dataclasses import dataclass, field
from enum import StrEnum

import pytest


def test_domain_record_mapping_keeps_defaults_explicit_conversions_and_ignores_unrelated_columns():
    from packages.platform_core.adapters.postgres.records import record

    class Status(StrEnum):
        ACTIVE = "active"

    @dataclass(frozen=True)
    class Item:
        id: str
        status: Status
        values: list[str] = field(default_factory=list)

    row = {"id": "A", "status": "active", "internal": "must not be copied"}
    first = record(Item, row, status=Status(row["status"]))
    second = record(Item, row, status=Status.ACTIVE)
    assert vars(first) == {"id": "A", "status": Status.ACTIVE, "values": []}
    assert first.status is Status.ACTIVE
    assert first.values is not second.values
    assert row["status"] == "active"
    with pytest.raises(TypeError):
        record(Item, {}, status=Status.ACTIVE)
    with pytest.raises(TypeError):
        record(Item, row, stauts=Status.ACTIVE)
