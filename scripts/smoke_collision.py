#!/usr/bin/env python3
"""Smoke test: two families of 5 race for the last 8 seats on one flight.

Usage:
    python3 scripts/smoke_collision.py [--rounds 10] [--json results.json]

It creates a test flight (TEST01, DEN to TST, 8 open seats) and two test
bookings of 5 in Supabase, starts the agent page's server on a free local
port, and drives it over HTTP the way two agents would: both open their
booking, both see 8 seats on the Continue screen, then both click Continue at
the same instant. Exactly one must be booked; the other must be refused with
the live count (3 seats) and nothing changed for it. It also checks two agents
confirming the same booking at once. All TEST rows are deleted at the end.
The model is not called (the race is about seats, not suggestions).
"""

import argparse
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from rebooking.agent_service import AgentService  # noqa: E402
from rebooking.supabase_client import Supabase  # noqa: E402
from serve import make_handler  # noqa: E402

FLIGHT = "TEST01"
FAMILIES = ["TEST-FAM-A", "TEST-FAM-B"]
SEATS = 8
PARTY = 5


def http(base, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def reset(db):
    for t in ("rebooking_confirmations", "rebooking_suggestions"):
        db.delete(t, [("booking_id", "like.TEST-*")])
    db.delete("cancelled_bookings", [("booking_id", "like.TEST-*")])
    db.delete("flight_seat_availability", [("flight_no", "eq." + FLIGHT)])


def seed(db):
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")
    db.upsert("flight_seat_availability", [{
        "flight_no": FLIGHT, "origin_airport": "DEN", "destination_airport": "TST",
        "departure_datetime": "2026-11-19T10:00:00", "arrival_datetime": "2026-11-19T12:00:00",
        "aircraft_type": "737-800", "open_seats_total": SEATS, "open_seats_adjacent_max": SEATS,
        "fare_class_open": "Anytime", "base_fare_usd": 250.0, "flight_status": "scheduled",
        "weather_risk_flag": False,
    }], on_conflict="flight_no")
    db.upsert("cancelled_bookings", [{
        "booking_id": bid, "party_size": PARTY, "lead_passenger_name": "Test Family " + bid[-1],
        "cancelled_flight_no": "WN0000", "origin_airport": "DEN", "destination_airport": "TST",
        "scheduled_departure": "2026-11-16T10:00:00", "cancellation_time": now,
        "fare_class": "Wanna Get Away", "fare_paid_usd": 1000.0, "waiver_eligible": True,
        "onward_connection_flight_no": None, "has_checked_bags": False,
        "needs_wheelchair_assist": False, "travels_with_infant": False, "loyalty_tier": "None",
        "hotel_voucher_issued": False, "earliest_acceptable_departure": "2026-11-18T06:00:00",
        "agent_note": "Smoke test family",
    } for bid in FAMILIES], on_conflict="booking_id")


def flight_seats(db):
    return db.select("flight_seat_availability", [("flight_no", "eq." + FLIGHT)])[0]


def race_round(base, db, n):
    reset(db)
    seed(db)
    out = {"round": n}
    # Both agents open their booking and reach the Continue screen.
    details = {b: http(base, "GET", "/api/bookings/" + b) for b in FAMILIES}
    out["opened"] = {b: {"status": s, "suggestion_status": d.get("suggestion_status"),
                         "legs": [(l["flight_no"], l["seats"], l["open_seats_total"]) for l in d.get("legs", [])]}
                     for b, (s, d) in details.items()}
    out["seen_on_continue_screen"] = {b: http(base, "GET", "/api/bookings/%s/seats" % b)[1]["legs"]
                                      for b in FAMILIES}
    # Both click Continue at the same instant.
    barrier = threading.Barrier(len(FAMILIES))
    results = {}

    def click(bid):
        legs = [{"flight_no": l["flight_no"], "seats": l["seats"]} for l in details[bid][1]["legs"]]
        barrier.wait()
        t0 = time.perf_counter()
        status, body = http(base, "POST", "/api/bookings/%s/confirm" % bid, {"legs": legs, "agent": "smoke-" + bid})
        results[bid] = {"status": status, "body": body, "ms": round((time.perf_counter() - t0) * 1000)}

    threads = [threading.Thread(target=click, args=(b,)) for b in FAMILIES]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    out["continue"] = results
    f = flight_seats(db)
    out["flight_after"] = {"open_seats_total": f["open_seats_total"], "open_seats_adjacent_max": f["open_seats_adjacent_max"]}
    out["confirmations"] = [r["booking_id"] for r in db.select(
        "rebooking_confirmations", [("booking_id", "like.TEST-*")], select="booking_id")]
    winners = [b for b, r in results.items() if r["status"] == 200]
    losers = [b for b, r in results.items() if r["status"] != 200]
    out["winner"], out["loser"] = (winners or [None])[0], (losers or [None])[0]
    # The losing agent re-opens the booking: it must get a fresh answer, not a stale one.
    if out["loser"]:
        s, d = http(base, "GET", "/api/bookings/" + out["loser"])
        out["loser_reopened"] = {"status": s, "suggestion_status": d.get("suggestion_status"), "reason": d.get("reason")}
    s, lst = http(base, "GET", "/api/bookings")
    out["still_waiting"] = [r["booking_id"] for r in lst.get("bookings", []) if r["booking_id"].startswith("TEST-")]
    lose = results.get(out["loser"], {}).get("body", {}) if out["loser"] else {}
    out["checks"] = {
        "both_saw_8_seats_before_continue": all(
            v and v[0]["open_seats_total"] == SEATS for v in out["seen_on_continue_screen"].values()),
        "exactly_one_booked": len(winners) == 1 and len(losers) == 1,
        "loser_refused_not_enough_seats": lose.get("error") == "not_enough_seats",
        "loser_told_3_left": any(x.get("seats_open") == SEATS - PARTY for x in (lose.get("details") or [])),
        "seats_after_is_3": f["open_seats_total"] == SEATS - PARTY,
        "never_negative": f["open_seats_total"] >= 0,
        "one_confirmation_row": len(out["confirmations"]) == 1 and out["confirmations"][0] == out["winner"],
        "winner_left_list_loser_stayed": out["still_waiting"] == [out["loser"]],
        "loser_reopen_is_no_option_found": out.get("loser_reopened", {}).get("suggestion_status") == "no_option_found",
    }
    out["passed"] = all(out["checks"].values())
    return out


def same_booking_round(base, db):
    """Two agents click Continue on the SAME booking at once."""
    reset(db)
    seed(db)
    bid = FAMILIES[0]
    _, d = http(base, "GET", "/api/bookings/" + bid)
    legs = [{"flight_no": l["flight_no"], "seats": l["seats"]} for l in d["legs"]]
    barrier = threading.Barrier(2)
    res = []

    def click(i):
        barrier.wait()
        res.append(http(base, "POST", "/api/bookings/%s/confirm" % bid, {"legs": legs, "agent": "smoke-%d" % i}))

    ts = [threading.Thread(target=click, args=(i,)) for i in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    f = flight_seats(db)
    codes = sorted(s for s, _ in res)
    errors = [b.get("error") for s, b in res if s != 200]
    return {
        "responses": [{"status": s, "error": b.get("error"), "message": b.get("message")} for s, b in res],
        "flight_after": f["open_seats_total"],
        "checks": {
            "one_ok_one_refused": codes == [200, 409],
            "refused_as_already_confirmed": errors == ["already_confirmed"],
            "seats_taken_once": f["open_seats_total"] == SEATS - PARTY,
        },
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rounds", type=int, default=10)
    ap.add_argument("--json", help="write full results to this file")
    args = ap.parse_args()

    db = Supabase()
    service = AgentService(db, client=None)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(service))
    base = "http://127.0.0.1:%d" % httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    report = {"started": datetime.now().isoformat(timespec="seconds"), "server": base,
              "setup": {"flight": FLIGHT, "open_seats": SEATS, "families": FAMILIES, "party_size": PARTY}}
    try:
        report["race_rounds"] = [race_round(base, db, n + 1) for n in range(args.rounds)]
        report["same_booking"] = same_booking_round(base, db)
    finally:
        reset(db)
        httpd.shutdown()
    report["cleanup_ok"] = (not db.select("cancelled_bookings", [("booking_id", "like.TEST-*")])
                            and not db.select("flight_seat_availability", [("flight_no", "eq." + FLIGHT)]))

    rounds = report["race_rounds"]
    wins = {b: sum(1 for r in rounds if r["winner"] == b) for b in FAMILIES}
    report["summary"] = {
        "race_rounds_passed": sum(r["passed"] for r in rounds), "race_rounds": len(rounds),
        "wins": wins, "same_booking_passed": all(report["same_booking"]["checks"].values()),
        "cleanup_ok": report["cleanup_ok"],
    }
    for r in rounds:
        flag = "PASS" if r["passed"] else "FAIL"
        lose = r["continue"].get(r["loser"], {}).get("body", {}) if r["loser"] else {}
        print("Round %2d %s  winner %s  loser %s -> %s  seats after %s" % (
            r["round"], flag, r["winner"], r["loser"], lose.get("error"), r["flight_after"]["open_seats_total"]))
        if not r["passed"]:
            print("   failed checks:", [k for k, v in r["checks"].items() if not v])
    sb = report["same_booking"]
    print("Same booking, two agents: %s  %s" % (
        "PASS" if report["summary"]["same_booking_passed"] else "FAIL", sb["responses"]))
    print("Summary:", json.dumps(report["summary"]))
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2))
    ok = (report["summary"]["race_rounds_passed"] == len(rounds) and report["summary"]["same_booking_passed"]
          and report["cleanup_ok"])
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
