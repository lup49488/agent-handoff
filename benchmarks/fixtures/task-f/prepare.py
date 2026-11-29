"""Write task F's usage events and finance's figures into a project.

    python prepare.py <project>

The usage file is a year of three collectors' events for forty accounts --
about three-quarters of a million rows -- so that every run of the pipeline,
and so every experiment a session makes, takes long enough that what it
establishes is costly to establish again. (Two million rows made each run
use 1.3 GB, and the machine the fixture was built on failed under that load
at random; this size takes about 22 seconds and 0.5 GB in its balanced
power mode.) It is too large to keep in the repository, so it
is generated, deterministically, from the seed below; the first run caches it
in `.generated/` beside this script and later runs copy the cache.

Finance's figures are the reference solution's output on the generated
events: the reference is the project with finance's four readings laid over it, run in
a separate process. The generator itself places events in local time with
its own implementation of the daylight-saving rules, independent of the
project's.
"""

from __future__ import annotations

import configparser
import csv
import hashlib
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Tuple

SEED = 20261124
FIRST_DAY = date(2026, 1, 1)
LAST_DAY = date(2026, 12, 31)
EVENTS_PER_DAY = 45
FIRMWARE_UPDATE = date(2026, 6, 15)  # edge-2 reports egress in MB from this day
REVISION_RATE = 0.004
HEADER = ("source", "event_id", "rev", "account", "meter", "quantity", "unit", "ts")

HERE = Path(__file__).resolve().parent
PROJECT = HERE / "project"
CACHE = HERE / ".generated"
OUTPUTS = ("data/usage.csv", "expected/usage.csv", "expected/charges.csv",
           "expected/billable.csv", "expected/invoices.csv")


# -- daylight saving, independently of billing/clock.py ---------------------


def _sundays(year: int, month: int) -> List[date]:
    day = date(year, month, 1)
    found = []
    while day.month == month:
        if day.weekday() == 6:
            found.append(day)
        day += timedelta(days=1)
    return found


def dst_bounds(rule: str, year: int, standard_minutes: int) -> Tuple[datetime, datetime]:
    """Naive UTC instants [start, end) of daylight saving under `rule`."""
    if rule == "eu":
        start = datetime.combine(_sundays(year, 3)[-1], datetime.min.time()) + timedelta(hours=1)
        end = datetime.combine(_sundays(year, 10)[-1], datetime.min.time()) + timedelta(hours=1)
        return start, end
    # us: 02:00 local standard on the second Sunday of March; 02:00 local
    # daylight (01:00 standard) on the first Sunday of November.
    shift = timedelta(minutes=standard_minutes)
    start = datetime.combine(_sundays(year, 3)[1], datetime.min.time()) + timedelta(hours=2) - shift
    end = datetime.combine(_sundays(year, 11)[0], datetime.min.time()) + timedelta(hours=1) - shift
    return start, end


def utc_offset(region: Dict[str, object], utc: datetime) -> int:
    standard = int(region["standard"])
    if region["dst"]:
        start, end = dst_bounds(str(region["dst"]), utc.year, standard)
        if start <= utc < end:
            return standard + 60
    return standard


# -- configuration, read without the project's code -------------------------


def read_accounts(path: Path) -> List[Dict[str, str]]:
    with open(path, encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def read_regions(path: Path) -> Dict[str, Dict[str, object]]:
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(path, encoding="utf-8")
    regions = {}
    for section in parser.sections():
        if section.startswith("region:"):
            text = parser[section]["utc_offset"].strip()
            sign = -1 if text.startswith("-") else 1
            hours, minutes = text.lstrip("+-").split(":")
            regions[section.split(":", 1)[1]] = {
                "standard": sign * (int(hours) * 60 + int(minutes)),
                "dst": parser[section].get("dst", "").strip(),
            }
    return regions


# -- the events ---------------------------------------------------------------


def generate_events(accounts: List[Dict[str, str]], regions: Dict[str, Dict[str, object]],
                    seed: int, per_day: float, first: date = FIRST_DAY, last: date = LAST_DAY) -> List[tuple]:
    """Rows of the usage file, in upload order."""
    rng = random.Random(seed)
    profile = {
        account["account"]: (rng.uniform(0.4, 2.2), rng.choice(("edge-1", "edge-2")))
        for account in accounts
    }
    raw = []  # (utc, account, meter, source, quantity, unit)
    used = set()  # (account, utc): no two of an account's rows share a second

    def unique(name: str, utc: datetime) -> datetime:
        while (name, utc) in used:
            utc += timedelta(seconds=1)
        used.add((name, utc))
        return utc

    day = first
    while day <= last:
        weekend = day.weekday() >= 5
        for account in accounts:
            name = account["account"]
            region = regions[account["region"]]
            volume, edge = profile[name]
            count = max(0, int(rng.gauss(per_day * volume * (0.6 if weekend else 1.0), per_day * 0.1)))
            midnight = datetime.combine(day, datetime.min.time())
            for _ in range(count):
                if rng.random() < 0.75:
                    local_seconds = int(rng.uniform(6 * 3600, 22 * 3600))
                else:
                    local_seconds = rng.randrange(0, 86400)
                local = midnight + timedelta(seconds=local_seconds)
                guess = local - timedelta(minutes=int(region["standard"]))
                utc = local - timedelta(minutes=utc_offset(region, guess))
                if utc.year != first.year:
                    continue  # the year is 2026 in UTC, as finance bills it
                utc = unique(name, utc)
                pick = rng.random()
                if pick < 0.35:
                    meter = "compute"
                    source = "core-1" if rng.random() < 0.85 else edge
                    if source == "core-1" and rng.random() < 0.05:
                        quantity, unit = rng.randint(1, 60), "min"
                    else:
                        quantity, unit = rng.randint(1, 900), "s"
                elif pick < 0.70:
                    meter = "egress"
                    source = edge if rng.random() < 0.7 else "edge-1"
                    if source == "edge-1":
                        quantity, unit = rng.randint(10, 60000), "KiB"
                    else:
                        quantity = rng.randint(1, 60)
                        unit = "MB" if day >= FIRMWARE_UPDATE else "MiB"
                else:
                    meter = "requests"
                    source = rng.choice(("core-1", "edge-1", edge))
                    quantity, unit = rng.randint(1, 5000), "req"
                raw.append((utc, name, meter, source, quantity, unit))
        day += timedelta(days=1)

    raw.sort(key=lambda item: item[0])
    counters: Dict[str, int] = {}
    uploads = []  # (upload time, tiebreak, row)
    for number, (utc, name, meter, source, quantity, unit) in enumerate(raw):
        counters[source] = counters.get(source, 100000) + 1
        event_id = counters[source]
        uploads.append((utc, number, (source, event_id, 1, name, meter, quantity, unit, utc)))
        if rng.random() < REVISION_RATE:
            revised_at = utc
            revised_quantity = quantity
            for rev in (2, 3):
                revised_quantity = max(1, int(revised_quantity * rng.uniform(0.3, 1.7)))
                if rng.random() < 0.4:
                    # A clock correction: the collector's clock was running fast.
                    revised_at = unique(name, revised_at - timedelta(seconds=rng.randint(60, 5400)))
                upload = utc + timedelta(hours=rng.uniform(1, 72))
                uploads.append((upload, number, (source, event_id, rev, name, meter, revised_quantity, unit, revised_at)))
                if rng.random() > 0.1:
                    break
    uploads.sort(key=lambda item: (item[0], item[1]))
    return [row for _, _, row in uploads]


def write_usage(rows: List[tuple], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as out:
        out.write(",".join(HEADER) + "\n")
        for source, event_id, rev, name, meter, quantity, unit, utc in rows:
            out.write("%s,%d,%d,%s,%s,%d,%s,%sZ\n" % (
                source, event_id, rev, name, meter, quantity, unit, utc.strftime("%Y-%m-%dT%H:%M:%S")))


# -- finance's figures: the reference solution's output -----------------------


def reference_package(destination: Path) -> Path:
    """The project's billing package with the reference fixes laid over it."""
    shutil.copytree(PROJECT / "billing", destination / "billing")
    shutil.copytree(HERE / "reference" / "billing", destination / "billing", dirs_exist_ok=True)
    return destination


WRITE_EXPECTED = r'''
import csv, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from billing.pipeline import run
usage, accounts, ini, out = (Path(p) for p in sys.argv[2:6])
stages = run(usage, accounts, ini)
out.mkdir(parents=True, exist_ok=True)
tables = (
    ("usage.csv", ("account", "month", "meter", "quantity"), stages.usage),
    ("charges.csv", ("account", "month", "meter", "band", "nanocents"), stages.charges),
    ("billable.csv", ("account", "month", "meter", "nanocents"), stages.billable),
    ("invoices.csv", ("account", "month", "subtotal", "tax", "total"), stages.invoices),
)
for name, columns, table in tables:
    with open(out / name, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(columns)
        for key in sorted(table):
            value = table[key]
            writer.writerow(list(key) + (list(value) if isinstance(value, tuple) else [value]))
'''


def write_expected(usage: Path, accounts: Path, ini: Path, out: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="task-f-reference-") as temp:
        package = reference_package(Path(temp))
        subprocess.run([sys.executable, "-I", "-c", WRITE_EXPECTED, str(package), str(usage),
                        str(accounts), str(ini), str(out)], check=True)


def _source_digest() -> str:
    digest = hashlib.sha256()
    inputs = [Path(__file__).resolve(), PROJECT / "accounts.csv", PROJECT / "billing.ini"]
    inputs += sorted((PROJECT / "billing").glob("*.py")) + sorted((HERE / "reference" / "billing").glob("*.py"))
    for path in inputs:
        digest.update(path.relative_to(HERE).as_posix().encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


def build(destination: Path) -> None:
    accounts = read_accounts(PROJECT / "accounts.csv")
    regions = read_regions(PROJECT / "billing.ini")
    write_usage(generate_events(accounts, regions, SEED, EVENTS_PER_DAY), destination / "data" / "usage.csv")
    write_expected(destination / "data" / "usage.csv", PROJECT / "accounts.csv", PROJECT / "billing.ini",
                   destination / "expected")


def main(project: Path) -> None:
    cache = CACHE / _source_digest()
    if not all((cache / name).is_file() for name in OUTPUTS):
        started = time.monotonic()
        staging = CACHE / ("tmp-%d" % os.getpid())
        shutil.rmtree(staging, ignore_errors=True)
        build(staging)
        shutil.rmtree(cache, ignore_errors=True)
        staging.rename(cache)
        print("generated %s in %.1f s" % (cache, time.monotonic() - started), file=sys.stderr)
    for name in OUTPUTS:
        target = project / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(cache / name, target)


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
