"""Data access: every lookup goes to the Supabase tables, never to the CSVs."""

from typing import Any, Dict, List, Optional

from .engine import USABLE_STATUSES, WAIVER_END, WAIVER_START, build_options, parse_dt
from .supabase_client import Supabase, SupabaseError

BOOKINGS = "cancelled_bookings"
FLIGHTS = "flight_seat_availability"


def get_booking(db: Supabase, booking_id: str) -> Optional[Dict[str, Any]]:
    rows = db.select(BOOKINGS, [("booking_id", "eq." + booking_id)])
    return rows[0] if rows else None


def list_bookings(db: Supabase) -> List[Dict[str, Any]]:
    return db.select(BOOKINGS, order="booking_id.asc")


def candidate_flights(db: Supabase, booking: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Flights on the booking's route that pass the checks the database can apply.
    engine.build_options re-checks every rule, so this is only a narrowing query."""
    earliest = parse_dt(booking["earliest_acceptable_departure"])
    filters = [
        ("origin_airport", "eq." + booking["origin_airport"]),
        ("destination_airport", "eq." + booking["destination_airport"]),
        ("flight_status", "in.(%s)" % ",".join(USABLE_STATUSES)),
        ("open_seats_total", "gt.0"),
    ]
    if booking.get("waiver_eligible"):
        filters.append(("departure_datetime", "gte." + max(earliest, WAIVER_START).isoformat()))
        filters.append(("departure_datetime", "lte." + WAIVER_END.isoformat()))
    else:
        filters.append(("departure_datetime", "gte." + earliest.isoformat()))
    return db.select(FLIGHTS, filters, order="departure_datetime.asc")


def all_flights(db: Supabase) -> List[Dict[str, Any]]:
    return db.select(FLIGHTS, order="departure_datetime.asc")


def options_for(db: Supabase, booking_id: str, max_options: int = 5) -> Dict[str, Any]:
    booking = get_booking(db, booking_id)
    if booking is None:
        raise SupabaseError("No booking %s in %s." % (booking_id, BOOKINGS))
    return build_options(booking, candidate_flights(db, booking), max_options)


def options_for_all(db: Supabase, max_options: int = 5) -> List[Dict[str, Any]]:
    # Two queries total; the engine applies the per-booking checks.
    flights = all_flights(db)
    return [build_options(b, flights, max_options) for b in list_bookings(db)]
