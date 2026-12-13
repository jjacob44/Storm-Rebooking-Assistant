"""Offline tests for the rebooking rules (no Supabase needed).

Run: python3 -m unittest discover tests
"""

import unittest

from rebooking.engine import build_options, party_composition


def booking(**kw):
    b = {
        "booking_id": "BKG-T1", "party_size": 4, "lead_passenger_name": "T. Test",
        "origin_airport": "DEN", "destination_airport": "MCO", "fare_class": "Wanna Get Away",
        "fare_paid_usd": 400.0, "waiver_eligible": True, "travels_with_infant": False,
        "earliest_acceptable_departure": "2026-11-18T08:00:00", "agent_note": "",
    }
    b.update(kw)
    return b


def flight(no, dep, seats, adjacent, status="scheduled", route=("DEN", "MCO")):
    return {
        "flight_no": no, "origin_airport": route[0], "destination_airport": route[1],
        "departure_datetime": dep, "arrival_datetime": None, "open_seats_total": seats,
        "open_seats_adjacent_max": adjacent, "fare_class_open": "Anytime",
        "flight_status": status, "weather_risk_flag": False,
    }


class PartyTests(unittest.TestCase):
    def test_children_from_note(self):
        p = party_composition(booking(party_size=5, agent_note="Two children in party of 5."))
        self.assertEqual((p["adults"], p["children"]), (3, 2))

    def test_infant_flag_means_one_child(self):
        p = party_composition(booking(party_size=2, travels_with_infant=True))
        self.assertEqual((p["adults"], p["children"]), (1, 1))


class OptionTests(unittest.TestCase):
    def test_together_ranks_before_apart(self):
        r = build_options(booking(), [
            flight("WN1", "2026-11-18T09:00", 4, 2),
            flight("WN2", "2026-11-19T09:00", 4, 4),
        ])
        self.assertEqual([o["legs"][0]["flight_no"] for o in r["options"]], ["WN2", "WN1"])
        self.assertEqual(r["options"][0]["rank_tier"], 1)

    def test_flight_checks(self):
        r = build_options(booking(), [
            flight("CXL", "2026-11-18T09:00", 9, 9, status="cancelled"),
            flight("EARLY", "2026-11-18T07:00", 9, 9),
            flight("LATE", "2026-11-24T09:00", 9, 9),               # outside waiver window
            flight("ROUTE", "2026-11-18T09:00", 9, 9, route=("DEN", "BWI")),
            flight("SMALL", "2026-11-18T09:00", 3, 3),              # fewer seats than party
        ])
        # Only SMALL passes the checks, and 3 seats cannot hold 4 people.
        self.assertEqual(r["options"], [])
        self.assertIsNotNone(r["manual_review"])

    def test_no_option_routes_to_manual_review(self):
        r = build_options(booking(party_size=1), [flight("CXL", "2026-11-18T09:00", 9, 9, status="cancelled")])
        self.assertEqual(r["options"], [])
        self.assertIn("Revenue Management", r["manual_review"])

    def test_non_eligible_not_limited_to_window(self):
        r = build_options(booking(waiver_eligible=False, party_size=1), [flight("WN9", "2026-11-25T09:00", 2, 2)])
        self.assertEqual(r["options"][0]["legs"][0]["flight_no"], "WN9")
        self.assertIsNone(r["options"][0]["fare"]["record_note"])

    def test_split_never_leaves_child_alone(self):
        # 2 adults + 2 children, only 2-seat flights: each flight must get 1 adult + 1 child.
        b = booking(agent_note="Two children in party of 4.")
        r = build_options(b, [
            flight("WN1", "2026-11-18T09:00", 2, 2),
            flight("WN2", "2026-11-18T12:00", 2, 2),
        ])
        self.assertEqual(len(r["options"]), 1)
        legs = r["options"][0]["legs"]
        self.assertEqual([(l["adults"], l["children"]) for l in legs], [(1, 1), (1, 1)])
        self.assertIn("3.5", legs[0]["clauses"])
        self.assertIn("each flight", r["options"][0]["fare"]["record_note"])

    def test_split_impossible_when_child_would_be_alone(self):
        # 1 adult + 1 infant, only 1-seat flights: no valid split.
        b = booking(party_size=2, travels_with_infant=True)
        r = build_options(b, [flight("WN1", "2026-11-18T09:00", 1, 1), flight("WN2", "2026-11-18T12:00", 1, 1)])
        self.assertEqual(r["options"], [])
        self.assertIsNotNone(r["manual_review"])


if __name__ == "__main__":
    unittest.main()
