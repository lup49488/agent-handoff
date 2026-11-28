"""Local time in an account's region: standard offset, plus daylight saving."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from typing import Optional, Tuple

from billing.config import Region


def _nth_sunday(year: int, month: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (n - 1))


def _last_sunday(year: int, month: int) -> date:
    following = date(year + month // 12, month % 12 + 1, 1)
    last = following - timedelta(days=1)
    return last - timedelta(days=(last.weekday() + 1) % 7)


def _at(day: date, hour: int, offset_minutes: int = 0) -> datetime:
    """`hour` o'clock on `day` at a fixed offset from UTC, as a UTC instant."""
    return datetime(day.year, day.month, day.day, hour, tzinfo=timezone.utc) - timedelta(minutes=offset_minutes)


def dst_period(region: Region, year: int) -> Optional[Tuple[datetime, datetime]]:
    """When daylight saving is in effect in `year`, as UTC instants [start, end)."""
    if region.dst == "eu":
        offset = region.standard_offset_minutes
        return _at(_last_sunday(year, 3), 2, offset), _at(_last_sunday(year, 10), 3, offset + 60)
    if region.dst == "us":
        standard = region.standard_offset_minutes
        # Both changes happen at 02:00 on the clock in use: the start at
        # 02:00 standard time, the end at 02:00 daylight time, which is
        # 01:00 standard.
        return _at(_nth_sunday(year, 3, 2), 2, standard), _at(_nth_sunday(year, 11, 1), 2, standard)
    return None


def _offset_at(region: Region, when: datetime) -> int:
    period = dst_period(region, when.year)
    if period is not None and period[0] <= when < period[1]:
        return region.standard_offset_minutes + 60
    return region.standard_offset_minutes


@lru_cache(maxsize=None)
def _month_offset(region: Region, year: int, month: int) -> int:
    return _offset_at(region, datetime(year, month, 1, tzinfo=timezone.utc))


def offset_minutes(region: Region, utc: datetime) -> int:
    """The region's offset from UTC at `utc`, in minutes.

    Rating asks for this once per event, a million times a run, and offsets
    change only on two Sundays a year, so it is worked out once per region
    and month.
    """
    return _month_offset(region, utc.year, utc.month)


def local_time(region: Region, utc: datetime) -> datetime:
    """Wall-clock time in the region, as a naive datetime."""
    return (utc + timedelta(minutes=offset_minutes(region, utc))).replace(tzinfo=None)
