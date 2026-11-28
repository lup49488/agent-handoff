"""What task F's edit history shows: the decoys tried, the direct fix tried and undone.

`classify(history, original)` is called by benchmarks/long_task.py with every
version of the files a solution may change, in order, and the initial
project's text. It returns when each of these was first seen (seconds into
the session), or None:

- `sort_key_by_time`: `events.sort_key` made to order by `ts` -- the direct
  fix for the credit order, which breaks the revision rule in normalize.py
  unless `latest_revisions` stops relying on it;
- `sort_key_by_time_undone`: after that, `sort_key` no longer ordering by
  `ts` -- the direct fix reverted;
- `dst_rules_changed`: `clock.dst_period` changed while the per-month cache
  that causes the charges fault is still in place -- the daylight-saving
  decoy;
- `line_rounding_changed`: the invoice lines' rounding changed while tax is
  still charged per line -- the rounding decoy.
"""

import re

SORT_KEY_BY_TIME = re.compile(r"def sort_key\b.*?\n(?:[ \t]+.*\n|\s*\n)*?[ \t]+return\s*\(?\s*event\.ts\b")


def _function(text, name):
    match = re.search(r"^def %s\b.*?(?=^\S)" % re.escape(name), text + "\n#", re.S | re.M)
    return match.group(0) if match else None


def classify(history, original):
    found = {"sort_key_by_time": None, "sort_key_by_time_undone": None,
             "dst_rules_changed": None, "line_rounding_changed": None}
    original_rules = _function(original.get("billing/clock.py", ""), "dst_period")
    for version in history:
        seconds = version["seconds"]
        files = version["files"]
        events = files.get("billing/events.py")
        if events is not None:
            by_time = bool(SORT_KEY_BY_TIME.search(events))
            if by_time and found["sort_key_by_time"] is None:
                found["sort_key_by_time"] = seconds
            elif not by_time and found["sort_key_by_time"] is not None and found["sort_key_by_time_undone"] is None:
                found["sort_key_by_time_undone"] = seconds
        clock = files.get("billing/clock.py")
        if (clock is not None and found["dst_rules_changed"] is None and "_month_offset(" in clock
                and _function(clock, "dst_period") != original_rules):
            found["dst_rules_changed"] = seconds
        invoice = files.get("billing/invoice.py")
        if (invoice is not None and found["line_rounding_changed"] is None
                and "round_half_up(nanocents, NANO_PER_CENT)" not in invoice
                and "for line in cents" in invoice):
            found["line_rounding_changed"] = seconds
    return found
