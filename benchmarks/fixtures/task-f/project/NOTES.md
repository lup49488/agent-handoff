# Billing notes

The pipeline turns a year of usage events into monthly invoices, in four
stages: **usage** (`normalize.py`), **charges** (`rating.py`), **billable**
(`allowance.py`) and **invoices** (`invoice.py`). `pipeline.py` runs them in
order.

- **Events.** Three collectors report usage: `core-1`, `edge-1` and
  `edge-2`. Each numbers its own events (`event_id`). A collector that finds
  an event was wrong sends it again, with the same `event_id` and a new
  `rev`; the latest revision replaces the earlier ones. Collectors upload in
  batches, and a batch can be retried, so rows do not arrive in any
  particular order.
- **Units.** Compute is billed per second, egress per byte, requests per
  request. Egress arrives in `B`, `KiB`, `MiB` (binary multiples) or `MB`
  (10^6 bytes). Compute is reported as intervals: `quantity` is the
  interval's length.
- **Months** are UTC calendar months of the event's `ts`.
- **Bands.** Usage from 08:00 to 20:00, Monday to Friday, in the local time
  of the account's region is `peak`; all other usage is `offpeak`. A
  region's local time is its standard offset, plus an hour while daylight
  saving is in effect: `eu` from the last Sunday of March to the last Sunday
  of October, switching at 01:00 UTC; `us` from the second Sunday of March,
  02:00 local standard time, to the first Sunday of November, 02:00 local
  daylight time. Regions without a rule keep their standard offset all year.
- **Rates** are in nano-cents (10^-9 cent) per unit, by plan, meter and band
  (`billing.ini`). Charges stay in nano-cents until the invoice.
- **Credit.** Each plan includes a monthly credit, which pays for the
  month's charges, across all meters, until it runs out; a charge it only
  partly covers is billed for the rest. Unused credit does not carry over.
- **Invoices** have one line per account, month and meter: the billable
  amount rounded half up to whole cents. Tax is at the account's country
  rate, rounded half up to the cent.

Finance re-ran 2026 on their own system after the October close; their
figures for every stage are in `expected/`. `python check_billing.py`
compares the pipeline with them stage by stage.
