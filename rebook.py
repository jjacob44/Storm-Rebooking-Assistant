#!/usr/bin/env python3
"""Storm Rebooking Assistant: list eligible itinerary options per booking.

Examples:
    python3 rebook.py BKG-10003
    python3 rebook.py BKG-10003 BKG-10008 --max-options 3
    python3 rebook.py --all
    python3 rebook.py BKG-10003 --json
    python3 rebook.py --all --no-ai      # skip the model's briefing

Each booking's checked options are sent to the OpenRouter model set in .env,
and its briefing is printed under the options. The rule checks decide what is
eligible; the model only explains options that already passed them.

Suggestions only: the agent confirms every booking, seating and fare with the customer.
"""

import argparse
import json
import sys
from datetime import datetime

from rebooking.service import options_for, options_for_all
from rebooking.summary import OpenRouter, OpenRouterError, summarize
from rebooking.supabase_client import Supabase, SupabaseError


def fmt_time(iso):
    return datetime.fromisoformat(iso).strftime("%a %d %b %H:%M")


def render(result):
    p = result["party"]
    who = "party of %d" % result["party_size"]
    if p["children"]:
        who += " (%d adult%s, %d child%s)" % (
            p["adults"], "" if p["adults"] == 1 else "s",
            p["children"], "" if p["children"] == 1 else "ren")
    lines = [
        "=" * 78,
        "%s  %s  %s  %s" % (result["booking_id"], result["lead_passenger_name"] or "", result["route"], who),
        "Fare class: %s | %s | earliest departure %s" % (
            result["fare_class"],
            "waiver eligible" if result["waiver_eligible"] else "NOT waiver eligible",
            fmt_time(result["earliest_acceptable_departure"])),
    ]
    if result["agent_note"]:
        lines.append("Agent note: %s" % result["agent_note"])
    if p["children"]:
        lines.append("Children inferred from: %s" % ", ".join(p["inferred_from"]))
    if p["warning"]:
        lines.append("WARNING: %s" % p["warning"])
    lines.append("-" * 78)

    if result["manual_review"]:
        lines.append(result["manual_review"])
        return "\n".join(lines)

    for i, opt in enumerate(result["options"], 1):
        lines.append("%d. [%s]" % (i, opt["type"]))
        for leg in opt["legs"]:
            group = "%d adult%s" % (leg["adults"], "" if leg["adults"] == 1 else "s")
            if leg["children"]:
                group += " + %d child%s" % (leg["children"], "" if leg["children"] == 1 else "ren")
            flags = []
            if leg["status"] != "scheduled":
                flags.append(leg["status"].upper())
            if leg["weather_risk"]:
                flags.append("weather risk")
            lines.append(
                "   %-7s dep %s  seats %d/%d open (%d adjacent) -> %s, %s%s" % (
                    leg["flight_no"], fmt_time(leg["departure"]), leg["seats_needed"], leg["open_seats"],
                    leg["adjacent_seats"], group,
                    "seated together" if leg["seated_together"] else "seated apart",
                    "  [%s]" % ", ".join(flags) if flags else ""))
            lines.append("           fare class open: %s | clauses passed: %s" % (
                leg["fare_class_open"], ", ".join(leg["clauses"])))
        if len(opt["legs"]) > 1:
            lines.append("   SPLIT: party travels on %d flights; every child is with an adult." % len(opt["legs"]))
        elif not opt["legs"][0]["seated_together"] and result["party"]["children"]:
            lines.append("   Seated apart: agent to seat each child next to an adult from the party.")
        lines.append("   %s" % opt["fare"]["line"])
        if opt["fare"]["record_note"]:
            lines.append("   Record: %s" % opt["fare"]["record_note"])
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("booking_ids", nargs="*", help="booking ids such as BKG-10003")
    ap.add_argument("--all", action="store_true", help="every booking in the table")
    ap.add_argument("--max-options", type=int, default=5, help="options per booking (default 5)")
    ap.add_argument("--json", action="store_true", help="print JSON instead of text")
    ap.add_argument("--no-ai", action="store_true", help="skip the OpenRouter briefing")
    args = ap.parse_args()
    if not args.all and not args.booking_ids:
        ap.error("give one or more booking ids, or --all")

    try:
        db = Supabase()
        if args.all:
            results = options_for_all(db, args.max_options)
        else:
            results = [options_for(db, b.strip().upper(), args.max_options) for b in args.booking_ids]
    except SupabaseError as e:
        sys.exit("Error: %s" % e)

    client = None
    if not args.no_ai:
        try:
            client = OpenRouter()
        except OpenRouterError as e:
            print("Note: model briefing skipped. %s" % e, file=sys.stderr)

    for r in results:
        if client is not None:
            try:
                r["ai_summary"] = summarize(r, client)
            except OpenRouterError as e:
                r["ai_summary"] = None
                r["ai_error"] = str(e)
        if not args.json:
            print(render(r))
            if r.get("ai_summary"):
                print("-" * 78)
                print("Assistant briefing (%s):" % client.model)
                print(r["ai_summary"])
            elif r.get("ai_error"):
                print("-" * 78)
                print("Assistant briefing unavailable: %s" % r["ai_error"][:200])
            sys.stdout.flush()

    if args.json:
        print(json.dumps(results, indent=2))
    else:
        if args.all:
            review = sum(1 for r in results if r["manual_review"])
            print("=" * 78)
            print("%d bookings, %d with options, %d to manual review." % (len(results), len(results) - review, review))


if __name__ == "__main__":
    main()
