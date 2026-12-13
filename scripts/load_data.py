#!/usr/bin/env python3
"""Load the two storm CSVs into Supabase (upsert, so it is safe to re-run).

Usage:
    python3 scripts/load_data.py [--bookings PATH] [--flights PATH]

Without paths it looks for the files in ./data/ and then in the parent folder,
matching cancelled_bookings*.csv and flight_seat_availability*.csv.
Malformed rows (for example a truncated last line) are skipped and reported.
"""

import argparse
import csv
import glob
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from rebooking.supabase_client import REPO_ROOT, Supabase, SupabaseError  # noqa: E402

SEARCH_DIRS = [REPO_ROOT / "data", REPO_ROOT.parent]

BOOKING_TYPES = {
    "booking_id": "text", "party_size": "int", "lead_passenger_name": "text",
    "cancelled_flight_no": "text", "origin_airport": "text", "destination_airport": "text",
    "scheduled_departure": "ts", "cancellation_time": "ts", "fare_class": "text",
    "fare_paid_usd": "num", "waiver_eligible": "bool", "onward_connection_flight_no": "text",
    "has_checked_bags": "bool", "needs_wheelchair_assist": "bool", "travels_with_infant": "bool",
    "loyalty_tier": "text", "hotel_voucher_issued": "bool",
    "earliest_acceptable_departure": "ts", "agent_note": "text",
}
BOOKING_REQUIRED = ["booking_id", "party_size", "origin_airport", "destination_airport",
                    "earliest_acceptable_departure"]

FLIGHT_TYPES = {
    "flight_no": "text", "origin_airport": "text", "destination_airport": "text",
    "departure_datetime": "ts", "arrival_datetime": "ts", "aircraft_type": "text",
    "open_seats_total": "int", "open_seats_adjacent_max": "int", "fare_class_open": "text",
    "base_fare_usd": "num", "flight_status": "text", "weather_risk_flag": "bool",
}
FLIGHT_REQUIRED = ["flight_no", "origin_airport", "destination_airport", "departure_datetime",
                   "open_seats_total", "open_seats_adjacent_max", "flight_status"]


def convert(value, kind):
    value = (value or "").strip()
    if value == "":
        return None
    if kind == "int":
        return int(value)
    if kind == "num":
        return float(value)
    if kind == "bool":
        if value.lower() in ("true", "t", "yes", "1"):
            return True
        if value.lower() in ("false", "f", "no", "0"):
            return False
        raise ValueError("not a boolean: %r" % value)
    if kind == "ts":
        for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"):
            try:
                return datetime.strptime(value, fmt).isoformat()
            except ValueError:
                pass
        raise ValueError("not a datetime: %r" % value)
    return value


def read_rows(path, types, required, key):
    good, bad = [], []
    with open(path, newline="") as f:
        for line_no, raw in enumerate(csv.DictReader(f), start=2):
            try:
                row = {col: convert(raw.get(col), kind) for col, kind in types.items()}
                missing = [c for c in required if row[c] is None]
                if missing:
                    raise ValueError("missing " + ", ".join(missing))
                if row.get("flight_status"):
                    row["flight_status"] = row["flight_status"].lower()
                good.append(row)
            except ValueError as e:
                bad.append((line_no, raw.get(key), str(e)))
    return good, bad


def find_file(pattern):
    for d in SEARCH_DIRS:
        hits = sorted(glob.glob(str(d / pattern)))
        if hits:
            return hits[0]
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bookings", help="path to the cancelled bookings CSV")
    ap.add_argument("--flights", help="path to the flight seat availability CSV")
    args = ap.parse_args()

    jobs = [
        ("cancelled_bookings", args.bookings or find_file("cancelled_bookings*.csv"),
         BOOKING_TYPES, BOOKING_REQUIRED, "booking_id"),
        ("flight_seat_availability", args.flights or find_file("flight_seat_availability*.csv"),
         FLIGHT_TYPES, FLIGHT_REQUIRED, "flight_no"),
    ]
    try:
        db = Supabase()
        for table, path, types, required, key in jobs:
            if not path:
                sys.exit("Could not find the CSV for %s; pass it with --bookings/--flights." % table)
            rows, bad = read_rows(path, types, required, key)
            db.upsert(table, rows, on_conflict=key)
            print("%s: loaded %d rows from %s" % (table, len(rows), Path(path).name))
            for line_no, ident, why in bad:
                print("  skipped line %d (%s): %s" % (line_no, ident, why))
    except SupabaseError as e:
        sys.exit("Error: %s" % e)


if __name__ == "__main__":
    main()
