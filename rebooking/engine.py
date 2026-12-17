"""Rebooking rules from REBOOKING_SPEC.md, as pure functions (no I/O).

A booking and a flight are plain dicts shaped like the Supabase rows.
"""

import itertools
import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

WAIVER_START = datetime(2026, 11, 18, 0, 0, 0)
WAIVER_END = datetime(2026, 11, 23, 23, 59, 59)
USABLE_STATUSES = ("scheduled", "delayed")  # spec 2.3; anything else is excluded
WAIVER_NOTE = "STORM WAIVER DEN NOV26"
MAX_SPLIT_FLIGHTS = 3

_NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}


def parse_dt(value: Any) -> Optional[datetime]:
    if value is None or isinstance(value, datetime):
        return value
    value = str(value).replace("Z", "").split("+")[0]
    return datetime.fromisoformat(value)


# --------------------------------------------------------------------------
# Party make-up
# --------------------------------------------------------------------------

def party_composition(booking: Dict[str, Any]) -> Dict[str, Any]:
    """Work out adults and children.

    The data has no adult/child columns, so children are inferred from the
    agent note ("Two children in party of 4") and travels_with_infant (at
    least one child). Everyone else is treated as an adult.
    """
    size = int(booking["party_size"])
    note = (booking.get("agent_note") or "").lower()
    children = 0
    sources = []
    m = re.search(r"\b(one|two|three|four|five|six|\d+)\s+(?:child|children|kids?)\b", note)
    if m:
        word = m.group(1)
        children = int(word) if word.isdigit() else _NUMBER_WORDS[word]
        sources.append("agent note")
    if booking.get("travels_with_infant"):
        if children == 0:
            children = 1
        sources.append("infant flag")
    warning = None
    if children >= size:
        children = size - 1
        warning = "Child count from the data leaves no adult; assumed 1 adult. Agent to confirm."
    return {
        "adults": size - children,
        "children": children,
        "inferred_from": sources,
        "warning": warning,
    }


# --------------------------------------------------------------------------
# Flight checks (spec "Flight checks", bulletin 2.1 to 2.4)
# --------------------------------------------------------------------------

def flight_checks(booking: Dict[str, Any], flight: Dict[str, Any]) -> Tuple[bool, List[str]]:
    """Return (passes, clauses_passed)."""
    clauses = []
    if (flight["origin_airport"], flight["destination_airport"]) != (
            booking["origin_airport"], booking["destination_airport"]):
        return False, clauses
    clauses.append("2.2")
    if (flight.get("flight_status") or "").lower() not in USABLE_STATUSES:
        return False, clauses
    clauses.append("2.3")
    dep = parse_dt(flight["departure_datetime"])
    if dep < parse_dt(booking["earliest_acceptable_departure"]):
        return False, clauses
    clauses.append("2.4")
    if booking.get("waiver_eligible"):
        if not (WAIVER_START <= dep <= WAIVER_END):
            return False, clauses
        clauses.append("2.1")
    return True, clauses


# --------------------------------------------------------------------------
# Options
# --------------------------------------------------------------------------

def _leg(flight, adults, children, clauses):
    size = adults + children
    return {
        "flight_no": flight["flight_no"],
        "departure": parse_dt(flight["departure_datetime"]).isoformat(timespec="minutes"),
        "arrival": (parse_dt(flight.get("arrival_datetime")).isoformat(timespec="minutes")
                    if flight.get("arrival_datetime") else None),
        "status": flight.get("flight_status"),
        "weather_risk": bool(flight.get("weather_risk_flag")),
        "fare_class_open": flight.get("fare_class_open"),
        "open_seats": int(flight["open_seats_total"]),
        "adjacent_seats": int(flight["open_seats_adjacent_max"]),
        "seats_needed": size,
        "seated_together": int(flight["open_seats_adjacent_max"]) >= size,
        "adults": adults,
        "children": children,
        "clauses": clauses,
    }


def _allocations(adults: int, children: int, k: int):
    """Every way to put the party on k flights, each flight getting at least
    one person and every child travelling with at least one adult."""
    def rec(a_left, c_left, slots):
        if slots == 1:
            if a_left + c_left == 0 or (c_left > 0 and a_left == 0):
                return
            yield [(a_left, c_left)]
            return
        for a in range(a_left + 1):
            for c in range(c_left + 1):
                if a + c == 0 or (c > 0 and a == 0):
                    continue
                for rest in rec(a_left - a, c_left - c, slots - 1):
                    yield [(a, c)] + rest
    yield from rec(adults, children, k)


def _split_options(flights, clauses_by_flight, adults, children):
    """Best allocation per combination of k flights, for the smallest k that works."""
    size = adults + children
    for k in range(2, min(MAX_SPLIT_FLIGHTS, size) + 1):
        found = []
        for combo in itertools.combinations(flights, k):
            best, best_key = None, None
            for alloc in _allocations(adults, children, k):
                if any(a + c > int(f["open_seats_total"]) for f, (a, c) in zip(combo, alloc)):
                    continue
                together = sum(a + c <= int(f["open_seats_adjacent_max"]) for f, (a, c) in zip(combo, alloc))
                # Prefer more groups seated together, then more people on the earlier flight.
                key = (-together, [-(a + c) for a, c in alloc])
                if best_key is None or key < best_key:
                    best, best_key = alloc, key
            if best is not None:
                legs = [_leg(f, a, c, clauses_by_flight[f["flight_no"]]) for f, (a, c) in zip(combo, best)]
                found.append(legs)
        if found:
            return found
    return []


def _together_splits(flights, clauses_by_flight, adults, children):
    """Split options of the shape the acceptance criteria describe: the lead
    passenger's group fills the largest adjacent block on one flight, and the
    rest of the party goes on one other eligible flight."""
    size = adults + children
    out = []
    for anchor in flights:
        k = min(int(anchor["open_seats_adjacent_max"]), int(anchor["open_seats_total"]), size - 1)
        if k < 1:
            continue
        # Lead (an adult) is in the anchor group. Keep as many children with
        # the lead as possible, as long as any child left over has an adult.
        alloc = None
        for c1 in range(min(children, k - 1), -1, -1):
            a1 = k - c1
            if a1 < 1 or a1 > adults:
                continue
            a2, c2 = adults - a1, children - c1
            if c2 > 0 and a2 == 0:
                continue
            alloc = (a1, c1, a2, c2)
            break
        if alloc is None:
            continue
        a1, c1, a2, c2 = alloc
        rest = a2 + c2
        others = [f for f in flights if f is not anchor and int(f["open_seats_total"]) >= rest]
        if not others:
            continue
        # Prefer a second flight that also seats its group together, then the earliest.
        others.sort(key=lambda f: (int(f["open_seats_adjacent_max"]) < rest,
                                   parse_dt(f["departure_datetime"])))
        second = others[0]
        lead_leg = _leg(anchor, a1, c1, clauses_by_flight[anchor["flight_no"]])
        lead_leg["includes_lead"] = True
        rest_leg = _leg(second, a2, c2, clauses_by_flight[second["flight_no"]])
        rest_leg["includes_lead"] = False
        out.append([lead_leg, rest_leg])
    out.sort(key=lambda legs: (
        -legs[0]["seats_needed"],                 # biggest group kept together first
        not legs[1]["seated_together"],
        max(l["departure"] for l in legs),
        legs[0]["departure"],
    ))
    seen, unique = set(), []
    for legs in out:  # the same two flights from either anchor: keep the better one
        key = frozenset(l["flight_no"] for l in legs)
        if key not in seen:
            seen.add(key)
            unique.append(legs)
    return unique


def fare_treatment(booking: Dict[str, Any], split: bool) -> Dict[str, Any]:
    fare_class = booking.get("fare_class") or "original"
    if booking.get("waiver_eligible"):
        paid = booking.get("fare_paid_usd")
        paid_txt = "$%.2f" % float(paid) if paid is not None else "the fare paid"
        record = "%s %s" % (WAIVER_NOTE, booking["booking_id"])
        return {
            "line": ("Waiver: no fare difference either way, no change fee, %s carries over, "
                     "%s benefits kept (3.1-3.4)." % (paid_txt, fare_class)),
            "record_note": record + (" (on each flight)" if split else ""),
            "clauses": ["3.1", "3.2", "3.3", "3.4"] + (["3.6"] if split else []),
        }
    return {
        "line": ("Not waiver eligible: %s change rules apply and any higher fare difference "
                 "is collected (4.1). Loyalty tier changes nothing (4.2)." % fare_class),
        "record_note": None,
        "clauses": ["4.1", "4.2", "4.4"],
    }


def build_options(booking: Dict[str, Any], flights: List[Dict[str, Any]],
                  max_options: int = 5) -> Dict[str, Any]:
    """Rank eligible itinerary options for one booking (spec "Families and parties")."""
    party = party_composition(booking)
    size = int(booking["party_size"])

    eligible, clauses_by_flight = [], {}
    for f in flights:
        ok, clauses = flight_checks(booking, f)
        if ok and int(f.get("open_seats_total") or 0) > 0:
            eligible.append(f)
            clauses_by_flight[f["flight_no"]] = clauses
    eligible.sort(key=lambda f: (parse_dt(f["departure_datetime"]), f["flight_no"]))

    singles = []
    for f in eligible:
        if int(f["open_seats_total"]) >= size:
            leg = _leg(f, party["adults"], party["children"], clauses_by_flight[f["flight_no"]])
            leg["includes_lead"] = True
            singles.append({
                "rank_tier": 1 if leg["seated_together"] else 3,
                "type": "together" if leg["seated_together"] else "one flight, seated apart",
                "legs": [leg],
            })
    together = [o for o in singles if o["rank_tier"] == 1]
    apart = [o for o in singles if o["rank_tier"] == 3]

    # When no flight can seat the whole party together, split it: the largest
    # side-by-side block on one flight (with the lead passenger) plus the rest
    # on another eligible flight. This ranks above "one flight, seated apart"
    # (acceptance criteria, split-party case). Every child stays with an adult.
    splits = []
    if size > 1 and not together:
        for legs in _together_splits(eligible, clauses_by_flight, party["adults"], party["children"]):
            splits.append({"rank_tier": 2, "type": "split across 2 flights", "legs": legs})
        if not splits and not apart:
            found = _split_options(eligible, clauses_by_flight, party["adults"], party["children"])
            found.sort(key=lambda legs: (
                -sum(l["seated_together"] for l in legs),
                max(l["departure"] for l in legs),
                min(l["departure"] for l in legs),
            ))
            for legs in found:
                legs[0]["includes_lead"] = True
                splits.append({"rank_tier": 4, "type": "split across %d flights" % len(legs), "legs": legs})

    options = (together + [o for o in splits if o["rank_tier"] == 2] + apart
               + [o for o in splits if o["rank_tier"] == 4])[:max_options]
    for o in options:
        o["fare"] = fare_treatment(booking, split=len(o["legs"]) > 1)
        if len(o["legs"]) > 1:
            for leg in o["legs"]:
                leg["clauses"] = leg["clauses"] + ["3.5"]

    return {
        "booking_id": booking["booking_id"],
        "lead_passenger_name": booking.get("lead_passenger_name"),
        "route": "%s-%s" % (booking["origin_airport"], booking["destination_airport"]),
        "party_size": size,
        "party": party,
        "fare_class": booking.get("fare_class"),
        "waiver_eligible": bool(booking.get("waiver_eligible")),
        "earliest_acceptable_departure": parse_dt(booking["earliest_acceptable_departure"]).isoformat(timespec="minutes"),
        "agent_note": booking.get("agent_note") or None,
        "options": options,
        "manual_review": None if options else
            "No flight passes every check. Route to Revenue Management for manual review (2.5, 4.3).",
    }
