"""Collector units, and the canonical unit each meter is billed in."""

from __future__ import annotations

CANONICAL = {"compute": "s", "egress": "B", "requests": "req"}

#: How many canonical units one reported unit is, by meter.
FACTORS = {
    "compute": {"s": 1, "min": 60},
    "egress": {
        "B": 1,
        "KiB": 1024,
        "MiB": 1024 ** 2,
        "MB": 1000 ** 2,  # edge-2, since its firmware update (decimal)
    },
    "requests": {"req": 1},
}


def to_canonical(meter: str, quantity: int, unit: str) -> int:
    try:
        return quantity * FACTORS[meter][unit]
    except KeyError:
        raise ValueError("no conversion for %s in %r" % (meter, unit)) from None
