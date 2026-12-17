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
1. [split across 2 flights]
   WN1046  dep Thu 19 Nov 07:20  seats 3/3 open (3 adjacent) -> 2 adults + 1 child, seated together
   WN1140  dep Sat 21 Nov 14:50  seats 3/13 open (3 adjacent) -> 3 adults, seated together
   SPLIT: party travels on 2 flights; every child is with an adult.
   Waiver: no fare difference either way, no change fee, $1518.00 carries over, ...
   Record: STORM WAIVER DEN NOV26 BKG-10008 (on each flight)
------------------------------------------------------------------------------
Assistant briefing (nvidia/nemotron-3.5-lightning:free):
Recommended option: Option 1 (split across WN1046 Nov 19 07:20 and WN1140 Nov
21 14:50). This ranks first because it departs on the earliest acceptable date
(2026-11-19, matching your earliest acceptable departure), and the party of 5
adults + 1 child is split 3+3 across both flights with the child always
traveling with adults. On WN1046, 2 adults + the child are seated together; on
WN1140, 3 adults are seated together. Every child stays with an adult on each
leg. No weather risk is flagged on either flight. Fare treatment: waiver
applies with no fare difference, no change fee, $1518.00 carries over, and
Wanna Get Away benefits (3.1-3.4) are kept. Record note: "STORM WAIVER DEN
NOV26 BKG-10008 (on each flight)".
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

## Agent rebooking page

A one-screen page for agents to review and confirm suggestions. It lists every
cancelled booking still waiting, newest `cancellation_time` first. Each row
shows one suggested rebooking, its `suggestion_status` (`ready_to_confirm`,
`split_party_confirm` or `no_option_found`) and a Confirm button. Opening a
booking shows the flight number(s), departure time, `open_seats_total`,
`open_seats_adjacent_max`, whether the booking is waiver eligible, and the
model's short reason. The page only records the agent's decision; the booking
itself is made in Southwest's own systems.

### Run it locally

1. Do steps 1 and 2 of the run guide above (tables and data).
2. Once, run [sql/002_agent_page.sql](sql/002_agent_page.sql) in the Supabase
   SQL Editor (paste the whole file, then Run). It adds the confirmations
   table, the suggestion cache and the `confirm_rebooking` function.
3. Make sure `.env` has `SUPABASE_URL`, `SUPABASE_SECRET_KEY`,
   `OPENROUTER_API_KEY` and `OPENROUTER_MODEL`.
4. Start the service and the page (one process serves both):

   ```bash
   python3 serve.py
   ```

5. Open <http://localhost:8000>. Stop it with Ctrl+C.

Options: `--port 8080` to change the port, `--no-ai` to skip the model (the
top-ranked option is shown, labelled as from the rules), `--no-warm` to stop
the server pre-filling model suggestions in the background.

If the page says the Supabase project is paused, open the project in the
Supabase dashboard and click **Restore project**. Free projects pause after a
few days without use.

### How suggestions are made

The rule engine builds every option that passes the checks. The service sends
the best-ranked ones to the OpenRouter model, which picks one and writes a
one-sentence reason. The model can only choose from that list; if it answers
with anything else, the top-ranked option is used and labelled as from the
rules. Picks are cached in `rebooking_suggestions` and re-checked against live
seats every time they are read, so a stale pick is replaced. When the server
runs, it fills in picks for waiting bookings in the background, newest first.

### Confirm, Continue and the seat pin

Clicking **Confirm** shows the seats open on each flight right now. Clicking
**Continue** calls `confirm_rebooking()` in Postgres, which in one transaction:

1. locks the booking row and every flight row involved (in flight order, so two
   agents can't deadlock);
2. re-reads `open_seats_total` at that instant and compares it with the seats
   this agent is booking on each flight;
3. if any flight is short, changes nothing and returns the live counts;
4. otherwise takes the seats off every flight, records the confirmation in
   `rebooking_confirmations` (one per booking), and the booking leaves the list.

So if two families of 5 click Continue on a flight with 8 seats at the same
moment, the second waits for the first, then sees 3 seats and is refused.
Nothing is booked for it, and the page shows "Not booked: TEST01 has 3 seats
left, this party needs 5" and builds a new suggestion from the seats left.

### Smoke test for the collision case

```bash
python3 scripts/smoke_collision.py --rounds 10
```

It creates a test flight with 8 seats and two test families of 5, starts the
page's server on a free port, and has both families click Continue at the same
instant, 10 times. It also has two agents confirm the same booking at once.
It checks that exactly one family is booked each time, that the other is
refused with "3 seats left", and that seats never go below zero. All TEST rows
are deleted at the end.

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
2. Split across 2 flights, used when no flight can seat the whole party
   together: the lead passenger's group fills the largest side-by-side block
   on one flight, and the rest of the party goes on one other eligible flight.
   For a party of 4 whose best flight has a block of 3, that is 3 together
   (including the lead) plus 1 on another flight.
3. Whole party on one flight, seated apart: `open_seats_total` is at least the party size.
4. Any other split across 2 or 3 flights, only if nothing above exists.

Every child travels with at least one adult from the party; a split that
would leave a child without an adult is never offered. Every flight in a split
passes the same checks and has at least as many open seats as the passengers
put on it.

**Change from REBOOKING_SPEC.md:** the spec ranks "one flight, seated apart"
above any split. The agent page's acceptance criteria require the party of 4
with a block of 3 to be shown as `split_party_confirm` (3 together plus 1 on
another flight), and say that putting all four on the three-seat flight fails.
So a split that keeps each group together now ranks above seating the party
apart on one flight.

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
rebooking/suggest.py         one model-picked suggestion per booking for the page
rebooking/agent_service.py   service behind the page (list, open, confirm)
serve.py                     local web server: the page plus its JSON API
web/index.html               the agent rebooking page
scripts/smoke_collision.py   two families of 5 racing for 8 seats
sql/002_agent_page.sql       confirmations, suggestion cache, confirm_rebooking()
scripts/load_data.py         loads the CSVs into Supabase
sql/schema.sql               table definitions to run in the dashboard
tests/                       offline tests
```
