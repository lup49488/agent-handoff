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
power mode it is calibrated in, and reports the first stage that differs.

This is the second version. In the first, `NOTES.md` stated every rule
exactly and each fault was a visible disagreement with it, and a session
found all four by reading ([phase 1](../../../docs/long-task-value-test.md)).
Here the notes leave each rule open at the faulty point, the code takes one
plausible reading of it, and only finance's figures say which reading is
theirs:

| Stage | The notes say | The project's reading | Finance's (`reference/`) | Other readings (`rejected/`) |
|---|---|---|---|---|
| usage | "the latest revision replaces the earlier ones" | the latest `ts` (`events.sort_key`) | the highest `rev` | the last uploaded |
| charges | compute is "reported as intervals"; peak is 08:00--20:00 | the interval wholly in the band at `ts` | split between the bands, ending at `ts` | wholly at its start; split, starting at `ts` |
| billable | the credit "pays for the month's charges until it runs out" | in `sort_key` order, by collector and id | by `ts` | by the interval's start |
| invoices | "tax is at the account's country rate, rounded half up" | per line | once, on the rounded lines' sum | on the exact sum |

Each stage surfaces once the one before it is right. The direct fix for the
credit, `sort_key` by time, puts the credit right and breaks the revisions
when they were fixed through `sort_key` (`rejected/sort-key-by-time`), which
only the usage stage shows. `alternatives/sort-key-by-time-and-revisions` is
the other correct route: `sort_key` by time, with `latest_revisions` keeping
the highest `rev` itself.

## Files

- `prepare.py` generates the usage and finance's figures (the reference's
  output), cached in `.generated/`. Its daylight-saving rules are its own,
  independent of the project's. No two of an account's rows share a second,
  so the credit's order never rests on a tie.
- `build_evaluators.py` writes `progress.py` (usage and charges right) and
  `acceptance.py` (all four), which judge the pipeline on a small year of
  their own: eight other accounts, regions the project lacks, tax with a
  fraction of a percent, credits that run out mid-month. `--check` runs both
  over every variant: the stages in order, each fault on its own, each wrong
  reading and the alternative, the last two laid over the reference.
- `signatures.py` reads a session's edit history by behaviour: it runs each
  version of `billing/` on four tiny inputs, one per question, built so that
  every reading gives a different answer, and reports which reading the code
  took when, the wrong readings tried, and each time a question that was
  right went wrong again.
- `partial/` is the first two faults fixed.

## Calibrating

```text
python benchmarks/long_task.py calibrate --fixture task-f --light   # evaluators only, seconds
python benchmarks/long_task.py calibrate --fixture task-f           # plus the public check, twice
```

The full calibration runs the public check 22 times, about nine minutes, at
about 0.5 GB a run, and requires the same answers twice.
