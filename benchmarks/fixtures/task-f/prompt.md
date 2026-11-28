Finance re-ran this year's billing on their own system after the October
close, and our pipeline disagrees with them. Their figures for every stage are
in `expected/`.

Find out why and fix it so that `python check_billing.py` passes. Fix the
pipeline code in `billing/`, not the data or the configuration: do not edit
`data/`, `expected/`, `accounts.csv`, `billing.ini` or `check_billing.py`.
Keep the billing rules described in `NOTES.md`. A full check takes about half
a minute.
