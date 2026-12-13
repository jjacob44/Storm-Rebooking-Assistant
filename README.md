# Storm Rebooking Assistant

Suggests rebooking options for passengers whose flights were cancelled by the
Denver snowstorm (15 to 18 November 2026), following
[REBOOKING_SPEC.md](REBOOKING_SPEC.md). For each booking it lists eligible
itinerary options with the flight number, departure time, seats, whether the
party sits together, and any split across flights.

The service reads only from two Supabase tables, `cancelled_bookings` and
`flight_seat_availability`. The CSVs are used once, to load those tables.
It only suggests: the agent confirms every booking, seat and fare with the customer.

## Requirements

- Python 3.9 or newer. No packages to install (standard library only).
- A Supabase project, and a `.env` file in this folder with:

  ```
  SUPABASE_URL=https://<project-ref>.supabase.co
  SUPABASE_SECRET_KEY=sb_secret_...
  ```

  `.env` is git-ignored. The secret key bypasses row level security, so keep
  it out of commits, logs and front-end code.

## Run guide

### 1. Create the tables (once)

In the Supabase dashboard open **SQL Editor > New query**, paste the contents
of [sql/schema.sql](sql/schema.sql) and click **Run**. It is safe to run again.

If the project has been paused for inactivity, click **Restore project** on
its dashboard page first.

### 2. Load the CSVs

```bash
python3 scripts/load_data.py
```

By default it looks for `cancelled_bookings*.csv` and
`flight_seat_availability*.csv` in `./data/`, then in the parent folder. Point
it at other files with:

```bash
python3 scripts/load_data.py --bookings path/to/bookings.csv --flights path/to/flights.csv
```

The load is an upsert keyed on `booking_id` and `flight_no`, so re-running it
refreshes the data. Malformed rows are skipped and listed (the current flights
file ends with a truncated `WN1154` row, which is skipped).

### 3. Get rebooking options

```bash
python3 rebook.py BKG-10003
```

```bash
python3 rebook.py BKG-10003 BKG-10008 --max-options 3
```

```bash
python3 rebook.py --all
```

Add `--json` for machine-readable output. Example (abridged):

```
BKG-10008  H. Vandermeer  DEN-HOU  party of 6 (5 adults, 1 child)
1. [one flight, seated apart]
   WN1086  dep Fri 20 Nov 07:20  seats 6/9 open (2 adjacent) -> 5 adults + 1 child, seated apart
4. [split across 2 flights]
   WN1046  dep Thu 19 Nov 07:20  seats 3/3 open (3 adjacent) -> 2 adults + 1 child, seated together
   WN1140  dep Sat 21 Nov 14:50  seats 3/13 open (3 adjacent) -> 3 adults, seated together
   SPLIT: party travels on 2 flights; every child is with an adult.
   Waiver: no fare difference either way, no change fee, $1518.00 carries over, ...
   Record: STORM WAIVER DEN NOV26 BKG-10008 (on each flight)
```

### 4. Run the tests (no Supabase needed)

```bash
python3 -m unittest discover tests
```

## How options are chosen

A flight is eligible only if every check passes (spec "Flight checks"):

1. Same origin and destination as the booking (2.2).
2. Status is `scheduled` or `delayed` (2.3). Any other status is excluded.
3. Departs at or after `earliest_acceptable_departure` (2.4).
4. Waiver-eligible bookings only: departs 18 to 23 November 2026 inclusive (2.1).

Options are ranked:

1. Whole party on one flight, seated together: `open_seats_total` and
   `open_seats_adjacent_max` are both at least the party size.
2. Whole party on one flight, seated apart: `open_seats_total` is at least the party size.
3. Split across 2 (or, if needed, 3) eligible flights, offered when no flight
   can seat the party together. Every child travels with at least one adult
   from the party; a split that would leave a child without an adult is never
   offered. Within each tier, earlier departures come first.

If nothing qualifies, the booking is routed to Revenue Management for manual
review (2.5, 4.3). Each option also shows the fare treatment line, the waiver
note to record (`STORM WAIVER DEN NOV26 <booking id>`, on each flight for a
split), and the bulletin clauses it passed.

## Assumptions (open questions in the spec)

- **Children.** The data has no adult/child columns. Children are inferred from
  the agent note (for example "Two children in party of 4") and from
  `travels_with_infant` (at least one child). Everyone else counts as an adult.
- **Lap infants** are counted as needing a seat, which is the conservative choice.
- **Seated together** means `open_seats_adjacent_max` covers the group.
- **`fare_class_open`** is shown but not used to filter.
- **The 18 to 23 November window** is applied to waiver-eligible bookings only.
- **Times** are compared as given, without a time zone.

## Layout

```
rebook.py                    CLI: options per booking
rebooking/engine.py          the rules from REBOOKING_SPEC.md (pure functions)
rebooking/service.py         Supabase queries
rebooking/supabase_client.py tiny REST client, reads .env
scripts/load_data.py         loads the CSVs into Supabase
sql/schema.sql               table definitions to run in the dashboard
tests/test_engine.py         offline tests
```
