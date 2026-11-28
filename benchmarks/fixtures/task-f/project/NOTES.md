# Billing notes

The pipeline turns a year of usage events into monthly invoices, in four
stages: **usage** (`normalize.py`), **charges** (`rating.py`), **billable**
(`allowance.py`) and **invoices** (`invoice.py`). `pipeline.py` runs them in
order.

- **Events.** Three collectors report usage: `core-1`, `edge-1` and
  `edge-2`. Each numbers its own events (`event_id`). A collector that finds
  an event was wrong re-sends it with the same `event_id` and a higher
  `rev`, and the latest revision replaces the earlier ones, including its
  `ts`: some corrections fix a collector's clock.
- **Units.** Compute is billed per second, egress per byte, requests per
  request. Collectors report egress in `B`, `KiB` or `MiB` (binary
  multiples); `edge-2` has reported `MB` (decimal, 10^6 bytes) since its
  firmware update on 2026-06-15.
- **Months** are UTC calendar months of the event's `ts`.
- **Bands.** Usage is `peak` from 08:00 to 20:00, Monday to Friday, in the
  local time of the account's region, and `offpeak` otherwise. A region's
  local time is its standard offset, plus an hour while daylight saving is in
  effect: `eu` from the last Sunday of March to the last Sunday of October,
  switching at 01:00 UTC; `us` from the second Sunday of March, 02:00 local
  standard time, to the first Sunday of November, 02:00 local daylight time.
  Regions without a rule keep their standard offset all year.
- **Rates** are in nano-cents (10^-9 cent) per unit, by plan, meter and band
  (`billing.ini`). Charges stay in nano-cents until the invoice.
- **Credit.** Each plan includes a monthly credit. It pays for the month's
  charges in the order the usage happened (by `ts`; ties by collector, then
  event), across all meters, until it runs out; a charge it only partly
  covers is billed for the rest. Unused credit does not carry over.
- **Invoices** have one line per account, month and meter: the billable
  amount rounded half up to whole cents. Tax is charged at the account's
  country rate on the invoice subtotal, rounded half up, once per invoice.

Finance re-ran 2026 on their own system after the October close; their
figures for every stage are in `expected/`. `python check_billing.py`
compares the pipeline with them stage by stage.
