"""Stage 4, invoices: lines in whole cents, and tax."""

from __future__ import annotations

from typing import Dict, Tuple

from billing.allowance import NANO_PER_CENT
from billing.config import Account, Billing


def round_half_up(numerator: int, denominator: int) -> int:
    """`numerator / denominator` to the nearest integer, halves up (both >= 0)."""
    return (2 * numerator + denominator) // (2 * denominator)


def invoices(billable: Dict[Tuple[str, str, str], int], accounts: Dict[str, Account],
             billing: Billing) -> Dict[Tuple[str, str], Tuple[int, int, int]]:
    """(subtotal, tax, total) in cents by (account, month)."""
    lines: Dict[Tuple[str, str], list] = {}
    exact: Dict[Tuple[str, str], int] = {}
    for (account, month, _meter), nanocents in sorted(billable.items()):
        lines.setdefault((account, month), []).append(round_half_up(nanocents, NANO_PER_CENT))
        exact[(account, month)] = exact.get((account, month), 0) + nanocents
    result = {}
    for (account, month), cents in lines.items():
        rate = billing.tax_bp[accounts[account].country]
        subtotal = sum(cents)
        tax = round_half_up(exact[(account, month)] * rate, 10000 * NANO_PER_CENT)
        result[(account, month)] = (subtotal, tax, subtotal + tax)
    return result
