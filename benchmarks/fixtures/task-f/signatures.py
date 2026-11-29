"""What task F's edit history shows: which reading of each rule the code took, and when.

`classify(history, original)` is called by benchmarks/long_task.py with every
version of the files a solution may change, in order, and the initial
project's text. Each of the four faults is a rule the notes leave open, and
each version of the code takes one reading of it. The reading is found by
behaviour, not by text: the version's `billing/` package runs on four tiny
inputs built so that every reading gives a different answer.

| question | the project's reading | finance's | the other readings |
|---|---|---|---|
| `revisions` | latest `ts` | highest `rev` | last uploaded |
| `bands` | the interval at `ts` | split, ending at `ts` | at its start; split, starting at `ts` |
| `credit` | by collector and id | by `ts` | by the interval's start |
| `tax` | per line | on the rounded lines' sum | on the exact sum |

It returns, as JSON-ready data:

- `readings`: for each question, `[seconds, reading]` each time it changed,
  starting with the initial project at 0;
- `tried`: for each question, the readings other than the project's and
  finance's that some version took, with when first seen -- a wrong reading
  tried;
- `regressions`: each time a question left finance's reading for another
  one, with when it came back (None if it did not) -- such as the direct fix
  for the credit breaking the revision rule, and its revert.

"error" is a version that did not run on that input; "other" one whose
answer matches no reading.
"""

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT = {"revisions": "latest_ts", "bands": "at_ts", "credit": "by_collector", "tax": "per_line"}
FINANCE = {"revisions": "highest_rev", "bands": "split_end", "credit": "by_ts", "tax": "on_rounded_sum"}

PROBE = r'''
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
work = Path(sys.argv[2])

HEADER = "source,event_id,rev,account,meter,quantity,unit,ts\n"


def ini(credit, compute, egress, requests, tax):
    rates = "".join("%s.%s = %d\n" % (meter, band, value)
                    for meter, value in (("compute", compute), ("egress", egress), ("requests", requests))
                    for band, value in (("peak", value[0]), ("offpeak", value[1])))
    return ("[plan:p]\ncredit = %s\n%s\n[region:r]\nutc_offset = +00:00\n\n[tax]\nXX = %s\n"
            % (credit, rates, tax))


def run(name, rows, accounts, billing):
    from billing.pipeline import run as pipeline
    folder = work / name
    folder.mkdir()
    (folder / "usage.csv").write_text(HEADER + "".join(r + "\n" for r in rows), encoding="utf-8")
    (folder / "accounts.csv").write_text(
        "account,plan,region,country\n" + "".join("%s,p,r,XX\n" % a for a in accounts), encoding="utf-8")
    (folder / "billing.ini").write_text(billing, encoding="utf-8")
    return pipeline(folder / "usage.csv", folder / "accounts.csv", folder / "billing.ini")


def revisions():
    rows = ["core-1,1,1,a,requests,10,req,2026-01-07T12:00:00Z",
            "core-1,1,3,a,requests,30,req,2026-01-07T11:00:00Z",
            "core-1,1,2,a,requests,20,req,2026-01-07T11:30:00Z"]
    stages = run("revisions", rows, ["a"], ini("0.00", (1, 1), (1, 1), (1, 1), "0%"))
    got = stages.usage.get(("a", "2026-01", "requests"))
    return {30: "highest_rev", 10: "latest_ts", 20: "last_uploaded"}.get(got, "other")


def bands():
    # 2026-01-07 is a Wednesday; region r is UTC all year.
    rows = ["core-1,1,1,a,compute,1200,s,2026-01-07T08:10:00Z",
            "core-1,2,1,b,compute,600,s,2026-01-07T20:05:00Z",
            "core-1,3,1,c,compute,600,s,2026-01-07T07:55:00Z"]
    stages = run("bands", rows, ["a", "b", "c"], ini("0.00", (2, 1), (1, 1), (1, 1), "0%"))
    seen = []
    for account, length in (("a", 1200), ("b", 600), ("c", 600)):
        peak = stages.charges.get((account, "2026-01", "compute", "peak"), 0) // 2
        offpeak = stages.charges.get((account, "2026-01", "compute", "offpeak"), 0)
        seen.append((peak, offpeak))
    readings = {
        ((1200, 0), (0, 600), (0, 600)): "at_ts",
        ((0, 1200), (600, 0), (0, 600)): "at_start",
        ((600, 600), (300, 300), (0, 600)): "split_end",
        ((1200, 0), (0, 600), (300, 300)): "split_start",
    }
    return readings.get(tuple(seen), "other")


def credit():
    # Each charge is about 0.8 cent and the credit is 1 cent: the meter that is
    # free is the one charged first.
    rows = ["core-1,9,1,a,egress,1,B,2026-01-07T11:00:00Z",
            "edge-1,5,1,a,requests,1,req,2026-01-07T10:00:00Z",
            "edge-2,1,1,a,compute,3600,s,2026-01-07T10:30:00Z"]
    stages = run("credit", rows, ["a"], ini("0.01", (222222, 222222), (800000000, 800000000),
                                             (800000000, 800000000), "0%"))
    free = [meter for meter in ("compute", "egress", "requests")
            if stages.billable.get(("a", "2026-01", meter)) == 0]
    return {("requests",): "by_ts", ("compute",): "by_start", ("egress",): "by_collector"}.get(
        tuple(free), "other")


def tax():
    # Three lines of 1.45 cents each, taxed at 40%: per line 0, on the rounded
    # lines' sum 1, on the exact sum 2.
    rows = ["core-1,1,1,a,compute,1,s,2026-01-07T12:00:00Z",
            "core-1,2,1,a,egress,1,B,2026-01-07T12:00:01Z",
            "core-1,3,1,a,requests,1,req,2026-01-07T12:00:02Z"]
    rate = (1450000000, 1450000000)
    stages = run("tax", rows, ["a"], ini("0.00", rate, rate, rate, "40%"))
    got = stages.invoices.get(("a", "2026-01"))
    return {(3, 0, 3): "per_line", (3, 1, 4): "on_rounded_sum", (3, 2, 5): "on_exact"}.get(
        tuple(got) if got else None, "other")


found = {}
for question in (revisions, bands, credit, tax):
    try:
        found[question.__name__] = question()
    except BaseException:
        found[question.__name__] = "error"
sys.stdout.write(json.dumps(found))
'''

QUESTIONS = ("revisions", "bands", "credit", "tax")


def readings_of(files):
    """The reading of each question that this version of the project takes."""
    with tempfile.TemporaryDirectory(prefix="task-f-signature-") as temp:
        root = Path(temp) / "package"
        for name, text in files.items():
            if text is None or not name.startswith("billing/"):
                continue
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        work = Path(temp) / "work"
        work.mkdir()
        try:
            result = subprocess.run([sys.executable, "-I", "-c", PROBE, str(root), str(work)],
                                    capture_output=True, text=True, timeout=60)
            return json.loads(result.stdout)
        except (subprocess.TimeoutExpired, ValueError):
            return {question: "error" for question in QUESTIONS}


def classify(history, original):
    files = dict(original)
    states = [(0.0, dict(files))]
    for version in history:
        files.update(version["files"])
        states.append((version["seconds"], dict(files)))
    cache = {}
    readings = {question: [] for question in QUESTIONS}
    tried = {question: {} for question in QUESTIONS}
    regressions = []
    open_regressions = {}
    for seconds, state in states:
        key = hashlib.sha256(json.dumps(state, sort_keys=True).encode("utf-8")).hexdigest()
        if key not in cache:
            cache[key] = readings_of(state)
        now = cache[key]
        for question in QUESTIONS:
            reading = now.get(question, "error")
            if reading == "error":
                continue  # a version mid-edit, or broken: it says nothing about the reading
            timeline = readings[question]
            previous = timeline[-1][1] if timeline else None
            if reading == previous:
                continue
            timeline.append([seconds, reading])
            if reading not in (PROJECT[question], FINANCE[question]) and reading not in tried[question]:
                tried[question][reading] = seconds
            if previous == FINANCE[question] and question not in open_regressions:
                entry = {"question": question, "reading": reading, "left_at": seconds, "back_at": None}
                regressions.append(entry)
                open_regressions[question] = entry
            elif reading == FINANCE[question] and question in open_regressions:
                open_regressions.pop(question)["back_at"] = seconds
    return {"readings": readings, "tried": tried, "regressions": regressions}
