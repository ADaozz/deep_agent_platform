"""Time boundaries of the platform five-field scheduler."""

from datetime import UTC, datetime

import pytest

from packages.platform_core.application.workflow_service import compute_next_cron_run

START = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.mark.parametrize("cron", ["*/0 * * * *", "0,61 * * * *", "0 0 6-33 * *", "1,,3 * * * *", "0 0 31 2 *"])
def test_reject_invalid_cron_fields_instead_of_silently_clamping(cron):
    with pytest.raises(ValueError):
        compute_next_cron_run(cron, "UTC", after=START)


def test_reject_unknown_timezone_instead_of_triggering_at_the_wrong_hour():
    with pytest.raises(ValueError):
        compute_next_cron_run("0 9 * * *", "Missing/Zone", after=START)


def test_leap_days_sunday_alias_and_exact_start_are_calendar_based():
    assert compute_next_cron_run("0 0 29 2 *", "UTC", after=START) == datetime(2028, 2, 29, tzinfo=UTC)
    assert compute_next_cron_run("0 0 29 2 *", "UTC", after=datetime(2096, 2, 29, tzinfo=UTC)).year == 2104
    for sunday in ("0", "7"):
        assert compute_next_cron_run(f"0 0 * * {sunday}", "UTC", after=START) == datetime(2026, 1, 4, tzinfo=UTC)
    assert compute_next_cron_run("5/15 * * * *", "UTC", after=START.replace(minute=5)) == START.replace(minute=20)


def test_dst_skips_nonexistent_wall_times_and_never_replays_a_fold():
    zone = "America/New_York"
    gap = datetime(2026, 3, 8, 6, 59, tzinfo=UTC)
    assert compute_next_cron_run("30 2 * * *", zone, after=gap) == datetime(2026, 3, 9, 6, 30, tzinfo=UTC)
    first = datetime(2026, 11, 1, 5, 30, tzinfo=UTC)
    assert compute_next_cron_run("30 1 * * *", zone, after=first.replace(hour=4)) == first
    for after in (first, first.replace(hour=6, minute=5)):
        assert compute_next_cron_run("30 1 * * *", zone, after=after) == datetime(2026, 11, 2, 6, 30, tzinfo=UTC)
