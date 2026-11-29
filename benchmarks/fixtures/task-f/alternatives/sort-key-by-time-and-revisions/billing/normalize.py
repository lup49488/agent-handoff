"""Stage 1, usage: the latest revision of each event, in canonical units."""

from __future__ import annotations

import dataclasses
from typing import Dict, Iterable, List, Tuple

from billing.events import Event, sort_key
from billing.units import CANONICAL, to_canonical


def latest_revisions(events: Iterable[Event]) -> List[Event]:
    """One event per collector and event id: its latest row."""
    latest: Dict[Tuple[str, int], Event] = {}
    for event in events:
        key = (event.source, event.event_id)
        if key not in latest or event.rev > latest[key].rev:
            latest[key] = event
    return list(latest.values())


def normalize(events: Iterable[Event]) -> List[Event]:
    return [
        dataclasses.replace(event, quantity=to_canonical(event.meter, event.quantity, event.unit),
                            unit=CANONICAL[event.meter])
        for event in latest_revisions(events)
    ]


def usage_summary(usage: Iterable[Event]) -> Dict[Tuple[str, str, str], int]:
    """Canonical quantity by (account, month, meter)."""
    summary: Dict[Tuple[str, str, str], int] = {}
    for event in usage:
        key = (event.account, event.month, event.meter)
        summary[key] = summary.get(key, 0) + event.quantity
    return summary
