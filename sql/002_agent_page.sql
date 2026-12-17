-- Storm Rebooking Assistant: tables and function for the agent rebooking page.
-- Run once in the Supabase dashboard (SQL Editor > New query > paste all > Run),
-- after sql/schema.sql. Safe to re-run.

-- One row per booking the agent has confirmed. A booking with a row here has
-- left the waiting list. The primary key means a booking can be confirmed once.
create table if not exists public.rebooking_confirmations (
  booking_id        text primary key references public.cancelled_bookings (booking_id),
  suggestion_status text not null
    check (suggestion_status in ('ready_to_confirm', 'split_party_confirm')),
  legs              jsonb not null,  -- per flight: flight_no, seats, seats_before, seats_after, ...
  reason            text,
  model             text,
  confirmed_by      text,
  confirmed_at      timestamptz not null default now()
);

-- The model's suggestion for each booking, cached so the page loads quickly.
create table if not exists public.rebooking_suggestions (
  booking_id        text primary key references public.cancelled_bookings (booking_id) on delete cascade,
  suggestion_status text not null
    check (suggestion_status in ('ready_to_confirm', 'split_party_confirm', 'no_option_found')),
  suggestion        jsonb,           -- the chosen option (legs), null for no_option_found
  reason            text,
  model             text,
  source            text not null default 'model',  -- 'model' or 'rules' (model unavailable)
  created_at        timestamptz not null default now()
);

alter table public.rebooking_confirmations enable row level security;
alter table public.rebooking_suggestions   enable row level security;

grant select, insert, update, delete on public.rebooking_confirmations to service_role;
grant select, insert, update, delete on public.rebooking_suggestions   to service_role;
-- Delete is used only by the smoke test to remove its own TEST- rows.
grant delete on public.cancelled_bookings       to service_role;
grant delete on public.flight_seat_availability to service_role;

-- confirm_rebooking: the seat pin.
--
-- Runs as one transaction. It locks the booking row and every flight row it
-- needs (in flight_no order, so two agents can never deadlock), then re-reads
-- open_seats_total at that instant and compares it with the seats this agent
-- is booking. If any flight has fewer seats than requested, nothing changes and
-- the caller gets the live counts back. Otherwise it takes the seats off every
-- flight and records the confirmation, all or nothing.
--
-- Two agents racing for the same seats are serialised by the row locks: the
-- second one waits, then sees the seats the first one left.
create or replace function public.confirm_rebooking(
  p_booking_id text,
  p_status     text,
  p_legs       jsonb,   -- [{"flight_no": "WN1092", "seats": 3, "seated_together": true, ...}, ...]
  p_reason     text default null,
  p_model      text default null,
  p_agent      text default null
) returns jsonb
language plpgsql
security invoker
set search_path = public
as $$
declare
  leg        jsonb;
  f          record;
  v_need     integer;
  v_short    jsonb := '[]'::jsonb;
  v_done     jsonb := '[]'::jsonb;
  v_new_open integer;
  v_new_adj  integer;
  v_open     integer;
  v_status   text;
begin
  if p_status not in ('ready_to_confirm', 'split_party_confirm') then
    return jsonb_build_object('ok', false, 'error', 'bad_status');
  end if;
  if jsonb_typeof(p_legs) <> 'array' or jsonb_array_length(p_legs) = 0 then
    return jsonb_build_object('ok', false, 'error', 'no_legs');
  end if;

  -- Serialise confirmations of the same booking.
  perform 1 from cancelled_bookings where booking_id = p_booking_id for update;
  if not found then
    return jsonb_build_object('ok', false, 'error', 'unknown_booking');
  end if;
  if exists (select 1 from rebooking_confirmations where booking_id = p_booking_id) then
    return jsonb_build_object('ok', false, 'error', 'already_confirmed');
  end if;

  -- Lock every flight this confirmation touches, in a fixed order.
  perform 1 from flight_seat_availability
   where flight_no in (select l ->> 'flight_no' from jsonb_array_elements(p_legs) l)
   order by flight_no
   for update;

  -- Pass 1: pin the live seat counts against the seats requested.
  for leg in select * from jsonb_array_elements(p_legs) loop
    v_need := (leg ->> 'seats')::integer;
    v_open := null;
    v_status := null;
    select open_seats_total, flight_status
      into v_open, v_status
      from flight_seat_availability
     where flight_no = leg ->> 'flight_no';
    if v_open is null or v_status = 'cancelled' or v_need is null or v_need < 1
       or v_open < v_need then
      v_short := v_short || jsonb_build_object(
        'flight_no', leg ->> 'flight_no',
        'seats_requested', v_need,
        'seats_open', coalesce(v_open, 0),
        'flight_status', v_status);
    end if;
  end loop;

  if jsonb_array_length(v_short) > 0 then
    return jsonb_build_object('ok', false, 'error', 'not_enough_seats', 'flights', v_short);
  end if;

  -- Pass 2: every flight has the seats, so take them.
  for leg in select * from jsonb_array_elements(p_legs) loop
    v_need := (leg ->> 'seats')::integer;
    select flight_no, open_seats_total, open_seats_adjacent_max
      into f
      from flight_seat_availability
     where flight_no = leg ->> 'flight_no';
    v_new_open := f.open_seats_total - v_need;
    -- The data only records the largest adjacent block, so after seating a
    -- group together we assume it came out of that block (conservative).
    if coalesce((leg ->> 'seated_together')::boolean, false) then
      v_new_adj := least(v_new_open, greatest(f.open_seats_adjacent_max - v_need, 0));
    else
      v_new_adj := least(v_new_open, f.open_seats_adjacent_max);
    end if;
    update flight_seat_availability
       set open_seats_total = v_new_open,
           open_seats_adjacent_max = v_new_adj
     where flight_no = f.flight_no;
    v_done := v_done || (leg || jsonb_build_object(
      'seats_before', f.open_seats_total,
      'seats_after', v_new_open));
  end loop;

  insert into rebooking_confirmations (booking_id, suggestion_status, legs, reason, model, confirmed_by)
  values (p_booking_id, p_status, v_done, p_reason, p_model, p_agent);

  -- This booking is done; its cached suggestion is no longer needed. Other
  -- bookings' suggestions are re-checked against live seats whenever they are
  -- read, and their own Continue is pinned here like this one.
  delete from rebooking_suggestions where booking_id = p_booking_id;

  return jsonb_build_object('ok', true, 'legs', v_done);
end;
$$;

-- Postgres lets everyone execute new functions by default. Only the secret key may.
revoke execute on function public.confirm_rebooking(text, text, jsonb, text, text, text) from public, anon, authenticated;
grant  execute on function public.confirm_rebooking(text, text, jsonb, text, text, text) to service_role;
