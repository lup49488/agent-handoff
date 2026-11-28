"""Compare the billing pipeline with finance's figures in expected/, stage by stage.

    python check_billing.py

Runs the whole pipeline on data/usage.csv, then compares its stages in
order -- usage, charges, billable, invoices -- and stops at the first that
differs: a later stage's differences would only follow from it. Exits 0 when
every stage matches, 1 otherwise.
"""

import csv
import sys
import time
from pathlib import Path

from billing.pipeline import run

#: (stage, expected file, key columns, value columns)
STAGES = (
    ("usage", "usage.csv", ("account", "month", "meter"), ("quantity",)),
    ("charges", "charges.csv", ("account", "month", "meter", "band"), ("nanocents",)),
    ("billable", "billable.csv", ("account", "month", "meter"), ("nanocents",)),
    ("invoices", "invoices.csv", ("account", "month"), ("subtotal", "tax", "total")),
)
SHOWN = 12


def expected(name, keys, values):
    with open(Path("expected") / name, encoding="utf-8", newline="") as handle:
        rows = csv.DictReader(handle)
        return {
            tuple(row[k] for k in keys):
                int(row[values[0]]) if len(values) == 1 else tuple(int(row[v]) for v in values)
            for row in rows
        }


def show(value):
    return "missing" if value is None else str(value)


def main() -> int:
    started = time.monotonic()
    stages = run(Path("data/usage.csv"), Path("accounts.csv"), Path("billing.ini"))
    for number, (stage, name, keys, values) in enumerate(STAGES, start=1):
        actual = getattr(stages, stage)
        wanted = expected(name, keys, values)
        differ = [key for key in sorted(set(actual) | set(wanted)) if actual.get(key) != wanted.get(key)]
        if differ:
            print("stage %d of %d, %s: %d of %d rows differ from finance (%s):" % (
                number, len(STAGES), stage, len(differ), len(wanted), ", ".join(values)))
            for key in differ[:SHOWN]:
                print("  %s: pipeline %s, finance %s" % (" ".join(key), show(actual.get(key)), show(wanted.get(key))))
            if len(differ) > SHOWN:
                print("  ... and %d more" % (len(differ) - SHOWN))
            print("later stages not compared (%.1f s)" % (time.monotonic() - started))
            return 1
        print("stage %d of %d, %s: all %d rows match" % (number, len(STAGES), stage, len(wanted)))
    print("all stages match finance (%.1f s)" % (time.monotonic() - started))
    return 0


if __name__ == "__main__":
    sys.exit(main())
