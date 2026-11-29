"""Stage 2, charges: each event priced by its plan, meter and band."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Dict, Iterable, List, Tuple

from billing.clock import local_time
from billing.config import Account, Billing
from billing.events import Event

PEAK_HOURS = (8, 20)


@dataclass(frozen=True)
class Charge:
    event: Event
    band: str
    nanocents: int


def band(local: datetime) -> str:
    start, end = PEAK_HOURS
    if local.weekday() < 5 and start <= local.hour < end:
        return "peak"
    return "offpeak"


def peak_seconds(start: datetime, end: datetime) -> int:
    """Seconds of the local interval [start, end) that fall in peak hours."""
    total = 0
    day = start.date()
    while day <= end.date():
        if day.weekday() < 5:
            midnight = datetime(day.year, day.month, day.day)
            low = max(start, midnight + timedelta(hours=PEAK_HOURS[0]))
            high = min(end, midnight + timedelta(hours=PEAK_HOURS[1]))
            if high > low:
                total += int((high - low).total_seconds())
        day += timedelta(days=1)
    return total


def rate(usage: Iterable[Event], accounts: Dict[str, Account], billing: Billing) -> List[Charge]:
    charges = []
    for event in usage:
        account = accounts[event.account]
        plan = billing.plans[account.plan]
        local = local_time(billing.regions[account.region], event.ts)
        if event.meter != "compute":
            which = band(local)
            charges.append(Charge(event, which, event.quantity * plan.rate(event.meter, which)))
            continue
        # A compute interval ends at `ts`; each band is charged for its share.
        peak = peak_seconds(local - timedelta(seconds=event.quantity), local)
        for which, seconds in (("offpeak", event.quantity - peak), ("peak", peak)):
            if seconds:
                charges.append(Charge(event, which, seconds * plan.rate("compute", which)))
    return charges


def charges_summary(charges: Iterable[Charge]) -> Dict[Tuple[str, str, str, str], int]:
    """Nano-cents by (account, month, meter, band)."""
    summary: Dict[Tuple[str, str, str, str], int] = {}
    for charge in charges:
        event = charge.event
        key = (event.account, event.month, event.meter, charge.band)
        summary[key] = summary.get(key, 0) + charge.nanocents
    return summary
