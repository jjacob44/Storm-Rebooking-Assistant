-- Storm Rebooking Assistant: Supabase schema.
-- Run this once in the Supabase dashboard (SQL Editor > New query > Run).
-- Safe to re-run: it only creates what is missing.
--
-- Dates are stored as `timestamp` (no time zone) because the source files do
-- not say whether times are local or UTC (open question in REBOOKING_SPEC.md).

create table if not exists public.cancelled_bookings (
  booking_id                    text primary key,
  party_size                    integer not null check (party_size > 0),
  lead_passenger_name           text,
  cancelled_flight_no           text,
  origin_airport                text not null,
  destination_airport           text not null,
  scheduled_departure           timestamp,
  cancellation_time             timestamp,
  fare_class                    text,
  fare_paid_usd                 numeric(10, 2),
  waiver_eligible               boolean not null default false,
  onward_connection_flight_no   text,
  has_checked_bags              boolean,
  needs_wheelchair_assist       boolean,
  travels_with_infant           boolean not null default false,
  loyalty_tier                  text,
  hotel_voucher_issued          boolean,
  earliest_acceptable_departure timestamp not null,
  agent_note                    text
);

create table if not exists public.flight_seat_availability (
  flight_no               text primary key,
  origin_airport          text not null,
  destination_airport     text not null,
  departure_datetime      timestamp not null,
  arrival_datetime        timestamp,
  aircraft_type           text,
  open_seats_total        integer not null default 0 check (open_seats_total >= 0),
  open_seats_adjacent_max integer not null default 0 check (open_seats_adjacent_max >= 0),
  fare_class_open         text,
  base_fare_usd           numeric(10, 2),
  flight_status           text not null,
  weather_risk_flag       boolean
);

-- The rebooking service filters flights by route and departure time.
create index if not exists flight_seat_availability_route_dep_idx
  on public.flight_seat_availability (origin_airport, destination_airport, departure_datetime);

-- Lock the tables down: only the secret (service role) key, which bypasses
-- RLS, can read or write. The public anon/publishable key gets nothing.
alter table public.cancelled_bookings       enable row level security;
alter table public.flight_seat_availability enable row level security;

-- Newer Supabase projects do not grant table access to the API roles
-- automatically. Give it to the secret key's role only.
grant select, insert, update on public.cancelled_bookings       to service_role;
grant select, insert, update on public.flight_seat_availability to service_role;
