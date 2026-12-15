"""Five-field workflow schedules. Dates and weekdays must both match."""

from __future__ import annotations

import calendar
import re
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_FIELD = re.compile(r"(\*|[0-9]+(?:-[0-9]+)?)(?:/([0-9]+))?")


def _field(raw: str, low: int, high: int) -> tuple[int, ...]:
    values = set()
    for part in raw.split(","):
        parsed = _FIELD.fullmatch(part)
        if not parsed:
            raise ValueError(f"Invalid cron field {raw!r}")
        base, stride = parsed.groups()
        step = int(stride or 1)
        start, end = low, high
        if base != "*":
            first, _, last = base.partition("-")
            start = int(first)
            end = int(last) if last else high if stride else start
        if not low <= start <= end <= high or step < 1:
            raise ValueError(f"Invalid cron field {raw!r}")
        values.update(range(start, end + 1, step))
    return tuple(sorted(values))


@lru_cache(maxsize=256)
def _parse(expr: str) -> tuple[tuple[int, ...], ...]:
    fields = expr.split()
    if len(fields) != 5:
        raise ValueError(f"Expected 5-field cron expression, got {expr!r}")
    ranges = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))
    return tuple(_field(raw, *bounds) for raw, bounds in zip(fields, ranges, strict=True))


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


def compute_next_cron_run(cron_expr: str, tz_name: str = "Asia/Shanghai", *, after: datetime | None = None) -> datetime:
    minutes, hours, days, months, weekdays = _parse(cron_expr.strip())
    try:
        zone = ZoneInfo(tz_name)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise ValueError(f"Invalid workflow timezone {tz_name!r}") from exc
    instant = _utc(after or datetime.now(UTC))
    local = instant.astimezone(zone).replace(tzinfo=None)
    # One Gregorian cycle is exhaustive even when a leap day must match a weekday.
    for year in range(local.year, min(local.year + 401, 10000)):
        for month in months:
            if year == local.year and month < local.month:
                continue
            last_day = calendar.monthrange(year, month)[1]
            for day in days:
                if day > last_day or (year == local.year and month == local.month and day < local.day):
                    continue
                date = datetime(year, month, day)
                weekday = date.isoweekday()
                if weekday not in weekdays and not (weekday == 7 and 0 in weekdays):
                    continue
                today = date.date() == local.date()
                for hour in hours:
                    if today and hour < local.hour:
                        continue
                    for minute in minutes:
                        if today and hour == local.hour and minute <= local.minute:
                            continue
                        wall = date.replace(hour=hour, minute=minute)
                        # fold=0 runs once during fall-back. Reject imaginary spring-forward minutes.
                        candidate = wall.replace(tzinfo=zone, fold=0).astimezone(UTC)
                        if candidate > instant and candidate.astimezone(zone).replace(tzinfo=None) == wall:
                            return candidate
    raise ValueError(f"No matching calendar date for cron {cron_expr!r}")


def next_schedule_time(
    schedule_type: str, expression: str | None, timezone: str, run_at: datetime | None, *, after: datetime
) -> datetime:
    if schedule_type == "once" and run_at:
        return _utc(run_at)
    if schedule_type == "cron" and expression:
        return compute_next_cron_run(expression, timezone, after=after)
    if schedule_type == "interval":
        seconds = int(expression or "3600")
        if seconds <= 0:
            raise ValueError("Interval must be positive")
        try:
            return _utc(after) + timedelta(seconds=max(30, seconds))
        except OverflowError as exc:
            raise ValueError("Interval out of range") from exc
    raise ValueError(f"Missing or invalid schedule parameters for {schedule_type!r}")
