"""Service behind the agent rebooking page.

Everything is read from and written to Supabase:
  cancelled_bookings, flight_seat_availability   source data
  rebooking_suggestions                          the model's pick per booking (cache)
  rebooking_confirmations                        what agents confirmed
  confirm_rebooking()                            the atomic seat pin (sql/002_agent_page.sql)
"""

import threading
import time
from typing import Any, Dict, List, Optional

from .engine import build_options
from .openrouter_client import OpenRouter
from .service import BOOKINGS, FLIGHTS
from .suggest import NONE, candidates, make_suggestion, same_option, status_for
from .supabase_client import Supabase, SupabaseError

SUGGESTIONS = "rebooking_suggestions"
CONFIRMATIONS = "rebooking_confirmations"


class ConfirmRejected(Exception):
    def __init__(self, code: str, message: str, details: Any = None):
        super().__init__(message)
        self.code, self.message, self.details = code, message, details


class AgentService:
    def __init__(self, db: Supabase, client: Optional[OpenRouter]):
        self.db = db
        self.client = client
        self._locks: Dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    # ---------------------------------------------------------------- reads

    def _lock(self, booking_id: str) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(booking_id, threading.Lock())

    def _flights(self) -> List[Dict[str, Any]]:
        return self.db.select(FLIGHTS, order="departure_datetime.asc")

    def _confirmed_ids(self) -> set:
        return {r["booking_id"] for r in self.db.select(CONFIRMATIONS, select="booking_id")}

    def _cached(self, booking_id: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
        filters = [("booking_id", "eq." + booking_id)] if booking_id else []
        return {r["booking_id"]: r for r in self.db.select(SUGGESTIONS, filters)}

    def waiting_bookings(self) -> List[Dict[str, Any]]:
        confirmed = self._confirmed_ids()
        rows = self.db.select(BOOKINGS, order="cancellation_time.desc.nullslast,booking_id.asc")
        return [b for b in rows if b["booking_id"] not in confirmed]

    @staticmethod
    def _still_valid(cached: Optional[Dict[str, Any]], result: Dict[str, Any]) -> bool:
        """A cached pick is used only if it is still one of the best checked options now."""
        if not cached:
            return False
        if cached["suggestion_status"] == NONE:
            return not result["options"]
        return any(same_option(cached["suggestion"], o) for o in candidates(result))

    def list_rows(self) -> List[Dict[str, Any]]:
        flights = self._flights()
        cache = self._cached()
        rows = []
        for b in self.waiting_bookings():
            result = build_options(b, flights)
            cached = cache.get(b["booking_id"])
            if self._still_valid(cached, result):
                option, status, source = cached["suggestion"], cached["suggestion_status"], cached["source"]
            else:
                cands = candidates(result)
                option = cands[0] if cands else None
                status, source = status_for(option), ("pending" if option else "rules")
            rows.append({
                "booking_id": b["booking_id"],
                "lead_passenger_name": b.get("lead_passenger_name"),
                "party_size": b["party_size"],
                "origin_airport": b["origin_airport"],
                "destination_airport": b["destination_airport"],
                "earliest_acceptable_departure": b["earliest_acceptable_departure"],
                "cancellation_time": b.get("cancellation_time"),
                "suggestion_status": status,
                "suggestion_source": source,
                "suggestion_summary": _summary(option),
                "suggestion_legs": [{"flight_no": l["flight_no"], "departure": l["departure"],
                                     "seats": l["seats_needed"], "together": l["seated_together"]}
                                    for l in (option or {}).get("legs", [])],
            })
        return rows

    def suggestion_for(self, booking_id: str, regenerate_if_stale: bool = True) -> Dict[str, Any]:
        """The booking, its checked options against live seats, and the one suggestion."""
        rows = self.db.select(BOOKINGS, [("booking_id", "eq." + booking_id)])
        if not rows:
            raise KeyError(booking_id)
        booking = rows[0]
        with self._lock(booking_id):
            flights = self._flights()
            result = build_options(booking, flights)
            cached = self._cached(booking_id).get(booking_id)
            if not self._still_valid(cached, result):
                if not regenerate_if_stale:
                    raise ConfirmRejected("suggestion_changed",
                                          "Seats changed since this suggestion was made. It has been refreshed.")
                pick = make_suggestion(result, self.client)
                cached = {"booking_id": booking_id, **pick}
                self.db.upsert(SUGGESTIONS, [cached], on_conflict="booking_id")
        return {"booking": booking, "result": result, "pick": cached,
                "flights": {f["flight_no"]: f for f in flights}}

    def detail(self, booking_id: str) -> Dict[str, Any]:
        s = self.suggestion_for(booking_id)
        booking, pick, flights, result = s["booking"], s["pick"], s["flights"], s["result"]
        confirmed = booking_id in self._confirmed_ids()
        legs = []
        option = pick.get("suggestion")
        for l in (option or {}).get("legs", []):
            f = flights.get(l["flight_no"], {})
            legs.append({
                "flight_no": l["flight_no"],
                "departure_datetime": f.get("departure_datetime", l["departure"]),
                "arrival_datetime": f.get("arrival_datetime"),
                "flight_status": f.get("flight_status", l["status"]),
                "weather_risk": bool(f.get("weather_risk_flag")),
                "open_seats_total": f.get("open_seats_total"),
                "open_seats_adjacent_max": f.get("open_seats_adjacent_max"),
                "seats": l["seats_needed"],
                "adults": l["adults"],
                "children": l["children"],
                "seated_together": l["seated_together"],
                "includes_lead": l.get("includes_lead", False),
                "clauses": l["clauses"],
            })
        return {
            "booking_id": booking_id,
            "lead_passenger_name": booking.get("lead_passenger_name"),
            "party_size": booking["party_size"],
            "party": result["party"],
            "origin_airport": booking["origin_airport"],
            "destination_airport": booking["destination_airport"],
            "earliest_acceptable_departure": booking["earliest_acceptable_departure"],
            "fare_class": booking.get("fare_class"),
            "fare_paid_usd": booking.get("fare_paid_usd"),
            "waiver_eligible": bool(booking.get("waiver_eligible")),
            "agent_note": booking.get("agent_note"),
            "suggestion_status": pick["suggestion_status"],
            "suggestion_source": pick.get("source"),
            "model": pick.get("model"),
            "reason": pick.get("reason"),
            "legs": legs,
            "fare": (option or {}).get("fare"),
            "confirmed": confirmed,
        }

    def live_seats(self, booking_id: str) -> List[Dict[str, Any]]:
        """Fresh seat counts for the suggestion's flights, read at this moment."""
        cached = self._cached(booking_id).get(booking_id)
        legs = ((cached or {}).get("suggestion") or {}).get("legs", [])
        if not legs:
            return []
        nos = ",".join(l["flight_no"] for l in legs)
        live = {f["flight_no"]: f for f in self.db.select(FLIGHTS, [("flight_no", "in.(%s)" % nos)])}
        return [{"flight_no": l["flight_no"], "seats": l["seats_needed"],
                 "open_seats_total": live.get(l["flight_no"], {}).get("open_seats_total"),
                 "open_seats_adjacent_max": live.get(l["flight_no"], {}).get("open_seats_adjacent_max")}
                for l in legs]

    # --------------------------------------------------------------- confirm

    def confirm(self, booking_id: str, submitted_legs: List[Dict[str, Any]], agent: Optional[str]) -> Dict[str, Any]:
        """Record the agent's confirmation. The seat pin happens inside Postgres."""
        # Use the pick the agent was shown. It is NOT re-checked against seats
        # here: the seat pin happens atomically inside confirm_rebooking().
        pick = self._cached(booking_id).get(booking_id)
        if booking_id in self._confirmed_ids():
            raise ConfirmRejected("already_confirmed", "This booking was already confirmed.")
        if not pick:
            raise ConfirmRejected("suggestion_changed",
                                  "The suggestion changed since the page loaded. It has been refreshed.")
        option = pick.get("suggestion")
        if not option:
            raise ConfirmRejected("no_option_found", "No flight met the rules, so there is nothing to confirm.")
        expected = sorted((l["flight_no"], int(l["seats_needed"])) for l in option["legs"])
        got = sorted((str(l.get("flight_no")), int(l.get("seats", 0))) for l in submitted_legs or [])
        if got != expected:
            raise ConfirmRejected("suggestion_changed",
                                  "The suggestion changed since the page loaded. It has been refreshed.")
        legs = [{
            "flight_no": l["flight_no"], "seats": l["seats_needed"], "adults": l["adults"],
            "children": l["children"], "seated_together": l["seated_together"],
            "includes_lead": l.get("includes_lead", False), "departure": l["departure"],
        } for l in option["legs"]]
        out = self.db.rpc("confirm_rebooking", {
            "p_booking_id": booking_id, "p_status": pick["suggestion_status"], "p_legs": legs,
            "p_reason": pick.get("reason"), "p_model": pick.get("model"), "p_agent": agent,
        })
        if out and out.get("ok"):
            return out
        err = (out or {}).get("error", "unknown")
        if err == "not_enough_seats":
            # Drop the stale pick so the next open builds one from live seats.
            self.db.delete(SUGGESTIONS, [("booking_id", "eq." + booking_id)])
            short = out.get("flights", [])
            msg = "; ".join("%s has %s seat%s left, this party needs %s" % (
                f["flight_no"], f["seats_open"], "" if f["seats_open"] == 1 else "s", f["seats_requested"])
                for f in short)
            raise ConfirmRejected(err, "Not booked: " + msg + ". Another agent took the seats first. "
                                  "A new suggestion is being built from the seats that are left.", short)
        if err == "already_confirmed":
            raise ConfirmRejected(err, "This booking was already confirmed.")
        raise ConfirmRejected(err, "Confirmation refused: %s" % err)

    # ---------------------------------------------------------------- warmer

    def warm(self, stop: threading.Event, pause: float = 1.0) -> None:
        """Fill in model suggestions for waiting bookings, newest cancellation first."""
        while not stop.is_set():
            try:
                pending = [r for r in self.list_rows() if r["suggestion_source"] == "pending"]
            except SupabaseError:
                pending = []
            if not pending:
                stop.wait(30)
                continue
            for r in pending:
                if stop.is_set():
                    return
                try:
                    self.suggestion_for(r["booking_id"])
                except Exception:  # keep warming the rest
                    pass
                stop.wait(pause)


def _summary(option: Optional[Dict[str, Any]]) -> Optional[str]:
    if not option:
        return None
    parts = []
    for l in option["legs"]:
        when = l["departure"].replace("T", " ")
        parts.append("%s %s (%d seat%s%s)" % (l["flight_no"], when, l["seats_needed"],
                                            "" if l["seats_needed"] == 1 else "s",
                                            ", together" if l["seated_together"] else ", apart"))
    return " + ".join(parts)
