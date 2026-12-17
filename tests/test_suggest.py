"""Offline tests for the agent page's suggestion rules (no Supabase, no model)."""

import unittest

from rebooking.engine import build_options
from rebooking.suggest import SPLIT, NONE, READY, candidates, make_suggestion, _parse_pick
from tests.test_engine import booking, flight


class FakeClient:
    model = "fake/model:free"

    def __init__(self, reply):
        self.reply = reply

    def chat(self, *a, **k):
        return self.reply


class SplitPartyCase(unittest.TestCase):
    """Party of 4 whose best flight has open_seats_adjacent_max 3 (acceptance criteria)."""

    def setUp(self):
        self.result = build_options(booking(party_size=4), [
            flight("WN1", "2026-11-19T09:00", 10, 3),   # plenty of seats, block of 3
            flight("WN2", "2026-11-19T15:00", 2, 2),
        ])

    def test_top_option_is_three_with_lead_plus_one(self):
        top = self.result["options"][0]
        self.assertEqual(len(top["legs"]), 2)
        lead, rest = top["legs"]
        self.assertEqual((lead["flight_no"], lead["seats_needed"], lead["includes_lead"]), ("WN1", 3, True))
        self.assertTrue(lead["seated_together"])
        self.assertEqual((rest["flight_no"], rest["seats_needed"]), ("WN2", 1))

    def test_never_all_four_on_the_three_block_flight(self):
        for o in candidates(self.result):
            self.assertGreater(len(o["legs"]), 1)

    def test_status_is_split_party_confirm(self):
        s = make_suggestion(self.result, FakeClient('{"option": 1, "reason": "Keeps three together."}'))
        self.assertEqual(s["suggestion_status"], SPLIT)
        self.assertEqual(s["source"], "model")
        self.assertIn("WN1", s["reason"])  # flight number added when the model omits it


class SuggestionTests(unittest.TestCase):
    def test_model_cannot_pick_outside_the_list(self):
        r = build_options(booking(party_size=1), [flight("WN1", "2026-11-19T09:00", 3, 3)])
        s = make_suggestion(r, FakeClient('{"option": 7, "reason": "made up"}'))
        self.assertEqual((s["source"], s["suggestion_status"]), ("rules", READY))

    def test_no_option_found(self):
        r = build_options(booking(party_size=5), [flight("WN1", "2026-11-19T09:00", 3, 3)])
        s = make_suggestion(r, FakeClient("{}"))
        self.assertEqual(s["suggestion_status"], NONE)
        self.assertIn("No flight met the rules", s["reason"])

    def test_parse_pick(self):
        self.assertEqual(_parse_pick('Sure: {"option": 2, "reason": "ok"}', 3), (2, "ok"))
        self.assertEqual(_parse_pick("no json", 3), (None, None))


if __name__ == "__main__":
    unittest.main()
