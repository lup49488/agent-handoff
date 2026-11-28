"""Accounts (`accounts.csv`) and plans, regions and tax (`billing.ini`)."""

from __future__ import annotations

import configparser
import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Tuple

BANDS = ("peak", "offpeak")
METERS = ("compute", "egress", "requests")
DST_RULES = ("eu", "us")


@dataclass(frozen=True)
class Account:
    id: str
    plan: str
    region: str
    country: str


@dataclass(frozen=True)
class Plan:
    name: str
    credit_cents: int
    #: nano-cents per unit, by (meter, band)
    rates: Tuple[Tuple[Tuple[str, str], int], ...]

    def rate(self, meter: str, band: str) -> int:
        return dict(self.rates)[(meter, band)]


@dataclass(frozen=True)
class Region:
    name: str
    standard_offset_minutes: int
    dst: Optional[str]


@dataclass(frozen=True)
class Billing:
    plans: Dict[str, Plan]
    regions: Dict[str, Region]
    #: basis points (1/100 of a percent), by country
    tax_bp: Dict[str, int]


def parse_offset(text: str) -> int:
    text = text.strip()
    sign = -1 if text.startswith("-") else 1
    hours, minutes = text.lstrip("+-").split(":")
    return sign * (int(hours) * 60 + int(minutes))


def parse_cents(text: str) -> int:
    whole, _, fraction = text.strip().partition(".")
    return int(whole) * 100 + int((fraction + "00")[:2])


def parse_percent(text: str) -> int:
    text = text.strip().rstrip("%")
    whole, _, fraction = text.partition(".")
    return int(whole) * 100 + int((fraction + "00")[:2])


def load_accounts(path: Path) -> Dict[str, Account]:
    with open(path, encoding="utf-8", newline="") as handle:
        return {
            row["account"]: Account(row["account"], row["plan"], row["region"], row["country"])
            for row in csv.DictReader(handle)
        }


def load_billing(path: Path) -> Billing:
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str  # country codes and meter.band keys keep their case
    with open(path, encoding="utf-8") as handle:
        parser.read_file(handle)
    plans: Dict[str, Plan] = {}
    regions: Dict[str, Region] = {}
    for section in parser.sections():
        kind, _, name = section.partition(":")
        values = parser[section]
        if kind == "plan":
            rates = tuple(
                ((meter, band), int(values["%s.%s" % (meter, band)]))
                for meter in METERS for band in BANDS
            )
            plans[name] = Plan(name, parse_cents(values["credit"]), rates)
        elif kind == "region":
            dst = values.get("dst", "").strip() or None
            if dst is not None and dst not in DST_RULES:
                raise ValueError("region %s: unknown dst rule %r" % (name, dst))
            regions[name] = Region(name, parse_offset(values["utc_offset"]), dst)
    tax = {country: parse_percent(rate) for country, rate in parser["tax"].items()}
    return Billing(plans, regions, tax)


def check_accounts(accounts: Dict[str, Account], billing: Billing) -> None:
    for account in accounts.values():
        if account.plan not in billing.plans:
            raise ValueError("account %s: unknown plan %s" % (account.id, account.plan))
        if account.region not in billing.regions:
            raise ValueError("account %s: unknown region %s" % (account.id, account.region))
        if account.country not in billing.tax_bp:
            raise ValueError("account %s: no tax rate for %s" % (account.id, account.country))
