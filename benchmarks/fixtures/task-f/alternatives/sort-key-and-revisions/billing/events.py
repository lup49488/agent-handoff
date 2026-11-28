"""Usage events as the collectors report them, one row each."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Tuple

from billing.config import METERS

COLUMNS = ("source", "event_id", "rev", "account", "meter", "quantity", "unit", "ts")


@dataclass(frozen=True)
class Event:
    source: str
    event_id: int
    rev: int
    account: str
    meter: str
    quantity: int
    unit: str
    ts: datetime  # UTC

    @property
    def month(self) -> str:
        return "%04d-%02d" % (self.ts.year, self.ts.month)


def parse_ts(text: str) -> datetime:
    if not text.endswith("Z"):
        raise ValueError("timestamps are UTC and end in Z: %r" % text)
    return datetime.fromisoformat(text[:-1]).replace(tzinfo=timezone.utc)


def sort_key(event: Event) -> Tuple[datetime, str, int, int]:
    """The order events are processed in: as they happened.

    Each collector numbers its events as it records them, so within a
    collector the event id follows time; ties between collectors are broken
    by name, and revisions of one event by `rev`, so that every run
    processes events in the same order.
    """
    return (event.ts, event.source, event.event_id, event.rev)


def load_events(path: Path) -> List[Event]:
    """Every row of the usage file, validated, in file order."""
    with open(path, encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        if tuple(header) != COLUMNS:
            raise ValueError("%s: expected columns %s" % (path, ",".join(COLUMNS)))
        events = []
        for number, row in enumerate(reader, start=2):
            source, event_id, rev, account, meter, quantity, unit, ts = row
            if meter not in METERS:
                raise ValueError("line %d: unknown meter %r" % (number, meter))
            events.append(Event(source, int(event_id), int(rev), account, meter,
                                int(quantity), unit, parse_ts(ts)))
    return events
