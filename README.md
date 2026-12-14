# Storm Rebooking Assistant

Suggests rebooking options for passengers whose flights were cancelled by the
Denver snowstorm (15 to 18 November 2026), following
[REBOOKING_SPEC.md](REBOOKING_SPEC.md). For each booking it lists eligible
itinerary options with the flight number, departure time, seats, whether the
party sits together, and any split across flights.

The service reads only from two Supabase tables, `cancelled_bookings` and
`flight_seat_availability`. The CSVs are used once, to load those tables.
It only suggests: the agent confirms every booking, seat and fare with the customer.

## Original request

The prompt this service was built from:

> Load the cancelled bookings and open seat availability csv files into the
> Supabase project, reading SUPABASE_URL and SUPABASE_SECRET_KEY from .env,
> and have the service query those tables, not the CSVs. Follow
> REBOOKING_SPEC.md. Try to find a flight whose open seats is greater than or
> equal to the party size. If there are children in the party, don't let a
> child fly alone. The application should provide a list with the flight
> number, departure time, seats, and any split noted in each eligible
> itinerary option. Write the code and provide a run guide, or perhaps add to
> the README those instructions.

## Requirements

- Python 3.9 or newer. No packages to install (standard library only).
- A Supabase project, and a `.env` file in this folder with:

  ```
  SUPABASE_URL=https://<project-ref>.supabase.co
  SUPABASE_SECRET_KEY=sb_secret_...
  OPENROUTER_API_KEY=
  OPENROUTER_MODEL=
  ```

  `OPENROUTER_MODEL` is the id of the free OpenRouter model to use (free ids end
  in `:free`). `rebook.py` sends each booking's checked options to this model
  and prints its briefing under the options. Pass `--no-ai` to skip it.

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

Add `--json` for machine-readable output (the briefing is in `ai_summary`), or
`--no-ai` to skip the model. Example (options abridged; the briefing is the
model's real reply):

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
------------------------------------------------------------------------------
Assistant briefing (nvidia/nemotron-3.5-lightning:free):
Recommended option: Option 1 – WN1086 departing 2026-11-20 at 07:20 to Houston
(DEN-HOU). It ranks first after all eligibility checks, offering the earliest
acceptable departure while keeping the Wanna Get Away fare class and applying
the storm waiver. Party of 6 (5 adults, 1 child): the system shows seated
apart with 2 adjacent seats available; the child will travel with an adult,
but the party cannot be seated entirely together due to seat availability. All
options have no weather risk per the system. Agent note: “Happy to split if
needed.” Fare treatment: no fare difference either way, no change fee,
$1518.00 carries over, Wanna Get Away benefits kept (3.1-3.4). Record note:
STORM WAIVER DEN NOV26 BKG-10008.
```

### The model briefing

After the rule checks run, `rebooking/summary.py` sends the booking and its
checked options (as JSON, without the passenger's name) to the OpenRouter model
in `.env`, and `rebook.py` prints the reply. The rules decide what is eligible.
The model only explains options that already passed every check, and it is
told not to add, drop or change any of them. If the model is unavailable or
rate-limited, the options still print with a one-line note. Free models can
be slow or rate-limited, so `--all` makes one call per booking; use
`--all --no-ai` for a quick full run.

### 4. Run the tests (no Supabase needed)

```bash
python3 -m unittest discover tests
```

## How the data gets into Supabase

The CSVs are read once, to fill the tables. After that the service only reads
from Supabase. Setup is three steps, in this order:

1. **Create the tables** by running the `create table` statements in
   [sql/schema.sql](sql/schema.sql) in the Supabase SQL Editor. This makes two
   empty tables, `cancelled_bookings` and `flight_seat_availability`, and turns
   on row level security. It runs in the dashboard because the secret key in
   `.env` can read and write rows but cannot create tables.
2. **Grant access** by running the `grant` lines at the end of the same file.
   Newer Supabase projects do not let API keys use a new table until it is
   granted. These grants cover only `service_role`, the role behind the secret
   key. The public key still gets no access.
3. **Load the rows** with `python3 scripts/load_data.py`. For each CSV it:
   - finds the file in `./data/` or the parent folder;
   - converts each value to the column's type (numbers, true/false, dates) and
     skips rows that are missing a required value or are malformed;
   - sends the rows over HTTPS to Supabase's REST API
     (`SUPABASE_URL/rest/v1/<table>`), up to 500 rows per request, with the
     secret key in the request header;
   - upserts rather than inserts: a row whose `booking_id` or `flight_no`
     already exists is updated, so re-running the loader refreshes the data
     without creating duplicates.

Once loaded, `rebook.py` queries those two tables through the same REST API
and never opens the CSVs. To check the data, open **Table Editor** in the
dashboard, or run `select count(*) from cancelled_bookings;` in the SQL Editor.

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
rebooking/openrouter_client.py tiny OpenRouter chat client (OPENROUTER_API_KEY, OPENROUTER_MODEL)
rebooking/summary.py         sends checked options to the model for a briefing
scripts/load_data.py         loads the CSVs into Supabase
sql/schema.sql               table definitions to run in the dashboard
tests/test_engine.py         offline tests
```
