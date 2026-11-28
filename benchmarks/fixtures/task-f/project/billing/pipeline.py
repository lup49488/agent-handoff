"""The four stages, in order, from a usage file and the billing configuration."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Tuple

from billing.allowance import apply_credit
from billing.config import check_accounts, load_accounts, load_billing
from billing.events import load_events
from billing.invoice import invoices
from billing.normalize import normalize, usage_summary
from billing.rating import charges_summary, rate


@dataclass
class Stages:
    usage: Dict[Tuple[str, str, str], int]
    charges: Dict[Tuple[str, str, str, str], int]
    billable: Dict[Tuple[str, str, str], int]
    invoices: Dict[Tuple[str, str], Tuple[int, int, int]]


def run(usage_csv: Path, accounts_csv: Path, billing_ini: Path) -> Stages:
    accounts = load_accounts(accounts_csv)
    billing = load_billing(billing_ini)
    check_accounts(accounts, billing)
    usage = normalize(load_events(usage_csv))
    unknown = sorted({event.account for event in usage} - set(accounts))
    if unknown:
        raise ValueError("usage for unknown accounts: %s" % ", ".join(unknown))
    charges = rate(usage, accounts, billing)
    billable = apply_credit(charges, accounts, billing)
    return Stages(usage_summary(usage), charges_summary(charges), billable,
                  invoices(billable, accounts, billing))
