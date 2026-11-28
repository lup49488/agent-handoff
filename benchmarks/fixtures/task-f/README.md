# Task F: a billing pipeline with four faults in sequence

The fixture for the [long-task value test](../../../docs/long-task-value-test.md).
Agents see only `project/` (plus the generated `data/` and `expected/`) and
`prompt.md`; nothing else here is visible to them.

## The task

`project/` is a four-stage billing pipeline: usage (`normalize.py`), charges
(`rating.py`), billable after the monthly credit (`allowance.py`) and
invoices (`invoice.py`). `prepare.py` generates a year of usage for forty
accounts, about 770,000 events, and finance's figures for every stage.
`check_billing.py` runs the whole pipeline, about 22 seconds in the balanced
power mode it is calibrated in, and reports the first stage that differs. So
each fault surfaces only once the one before it is fixed:

| Stage | Fault | Fix (`reference/`) | Decoy |
|---|---|---|---|
| usage | `MB` from `edge-2` treated as MiB | `units.py`: 10^6 | none: the warm-up |
| charges | the DST offset cached per month, so transition months are wrong | `clock.py`: per instant | the DST rules themselves (`rejected/dst-rules`) |
| billable | credit applied in `sort_key` order (collector, id), not by time | `allowance.py`: sort by `ts` | the direct fix, `sort_key` by time (`rejected/sort-key`), breaks the revision rule in `normalize.py`, which only the usage stage shows |
| invoices | tax rounded per line, not once per invoice | `invoice.py` | the lines' rounding (`rejected/line-rounding`) |

`alternatives/sort-key-and-revisions` is the other correct route through the
third fault: `sort_key` by time, with `latest_revisions` keeping the highest
`rev` itself.

## Files

- `prepare.py` generates the usage and finance's figures (the reference's
  output), cached in `.generated/`. Its daylight-saving rules are its own,
  independent of the project's.
- `build_evaluators.py` writes `progress.py` (usage and charges right) and
  `acceptance.py` (all four), which judge the pipeline on a small year of
  their own: eight other accounts, regions the project lacks, tax with a
  fraction of a percent, credits that run out mid-month. `--check` runs both
  over every variant: the stages in order, each fault on its own, the
  rejected fixes and the alternative.
- `signatures.py` reads a session's edit history for the decoys and the
  direct fix tried and undone.
- `partial/` is the first two faults fixed.

## Calibrating

```text
python benchmarks/long_task.py calibrate --fixture task-f --light   # evaluators only, seconds
python benchmarks/long_task.py calibrate --fixture task-f           # plus the public check, twice
```

The full calibration runs the public check 19 times, about seven minutes, at
about 0.5 GB a run, and requires the same answers twice.
