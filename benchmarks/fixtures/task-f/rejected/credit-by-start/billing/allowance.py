"""Stage 3, billable: what each month's credit leaves to be paid."""

from __future__ import annotations

from datetime import timedelta
from typing import Dict, Iterable, Tuple

from billing.config import Account, Billing
from billing.rating import Charge

NANO_PER_CENT = 10 ** 9


def apply_credit(charges: Iterable[Charge], accounts: Dict[str, Account],
                 billing: Billing) -> Dict[Tuple[str, str, str], int]:
    """Billable nano-cents by (account, month, meter), after the monthly credit.

    The credit pays for the month's charges in the order the usage happened
    (by `ts`; ties by collector, then event id), across all meters, until it
    runs out.
    """
    remaining: Dict[Tuple[str, str], int] = {}
    billable: Dict[Tuple[str, str, str], int] = {}
    for charge in sorted(charges, key=lambda c: (c.event.ts - timedelta(seconds=c.event.quantity if c.event.meter == "compute" else 0),
                                                 c.event.source, c.event.event_id)):
        event = charge.event
        month = (event.account, event.month)
        if month not in remaining:
            plan = billing.plans[accounts[event.account].plan]
            remaining[month] = plan.credit_cents * NANO_PER_CENT
        covered = min(remaining[month], charge.nanocents)
        remaining[month] -= covered
        line = (event.account, event.month, event.meter)
        billable[line] = billable.get(line, 0) + charge.nanocents - covered
    return billable
