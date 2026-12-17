"""One suggestion per booking for the agent page.

The rule engine builds the checked options. The OpenRouter model picks one of
the best-ranked ones and gives a short reason. The model can only choose from
options that already passed every check; anything else it returns is ignored
and the top-ranked option is used instead, marked as source "rules".
"""

import json
import re
from typing import Any, Dict, List, Optional

from .openrouter_client import OpenRouter, OpenRouterError

READY = "ready_to_confirm"
SPLIT = "split_party_confirm"
NONE = "no_option_found"

PICK_PROMPT = """You help Southwest contact center agents rebook passengers whose flights were \
cancelled by the November 2026 Denver snowstorm. You get one booking and a numbered list of \
rebooking options. Every option has ALREADY passed all eligibility checks (route, status, \
earliest departure, storm waiver window, enough open seats, every child with an adult).

Pick the single option the agent should confirm. Prefer the earliest arrival for the whole \
party (whole_party_arrives), fewer delays and no weather risk, and respect the agent note. \
Reply with JSON only, no markdown: \
{"option": <number>, "reason": "<one sentence, at most 30 words, for the agent>"}
The reason must name the chosen flight number(s) and use only the facts given. Never invent \
flights, dates, times or seats."""


def status_for(option: Optional[Dict[str, Any]]) -> str:
    if not option:
        return NONE
    return SPLIT if len(option["legs"]) > 1 else READY


def candidates(result: Dict[str, Any], limit: int = 5) -> List[Dict[str, Any]]:
    """The options in the best rank tier that exists (the model chooses among these)."""
    opts = result["options"]
    if not opts:
        return []
    best = min(o["rank_tier"] for o in opts)
    tier = [o for o in opts if o["rank_tier"] == best]
    if best == 2:
        # Split-party case: keep only splits that seat the largest group with the
        # lead passenger, as the top-ranked one does (acceptance criteria).
        top = tier[0]["legs"]
        tier = [o for o in tier if o["legs"][0]["seats_needed"] == top[0]["seats_needed"]
                and o["legs"][1]["seated_together"] == top[1]["seated_together"]]
    return tier[:limit]


def _brief(option: Dict[str, Any]) -> Dict[str, Any]:
    arrivals = [l["arrival"] or l["departure"] for l in option["legs"]]
    return {
        "type": option["type"],
        "whole_party_arrives": max(arrivals),
        "legs": [{k: l[k] for k in ("flight_no", "departure", "arrival", "status", "weather_risk",
                                     "open_seats", "adjacent_seats", "seats_needed",
                                     "seated_together", "adults", "children")}
                 for l in option["legs"]],
    }


def _parse_pick(text: str, n: int):
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None, None
    try:
        data = json.loads(m.group(0))
        idx = int(data.get("option"))
    except (ValueError, TypeError):
        return None, None
    if not 1 <= idx <= n:
        return None, None
    reason = str(data.get("reason") or "").strip()
    return idx, reason[:400]


def no_option_reason(result: Dict[str, Any]) -> str:
    return ("No flight met the rules for this booking: none on %s departs at or after %s%s with "
            "enough open seats, and no split keeps every child with an adult. Route to Revenue "
            "Management for manual review (2.5, 4.3)." % (
                result["route"], result["earliest_acceptable_departure"].replace("T", " "),
                " inside the 18 to 23 November waiver window" if result["waiver_eligible"] else ""))


def make_suggestion(result: Dict[str, Any], client: Optional[OpenRouter]) -> Dict[str, Any]:
    """Return {suggestion_status, suggestion (option or None), reason, model, source}."""
    cands = candidates(result)
    if not cands:
        return {"suggestion_status": NONE, "suggestion": None, "reason": no_option_reason(result),
                "model": None, "source": "rules"}

    if client is not None:
        payload = {
            "booking": {k: result[k] for k in ("route", "party_size", "party", "fare_class",
                                               "waiver_eligible", "earliest_acceptable_departure",
                                               "agent_note")},
            "options": [dict(number=i + 1, **_brief(o)) for i, o in enumerate(cands)],
        }
        try:
            text = client.chat(json.dumps(payload, indent=1), system=PICK_PROMPT, temperature=0.1,
                               max_tokens=800, reasoning={"enabled": False})
            idx, reason = _parse_pick(text, len(cands))
            if idx:
                chosen = cands[idx - 1]
                nos = [l["flight_no"] for l in chosen["legs"]]
                if reason and not any(n in reason for n in nos):
                    reason = "%s: %s" % (" + ".join(nos), reason)
                return {"suggestion_status": status_for(chosen), "suggestion": chosen,
                        "reason": reason or "Chosen by the model.", "model": client.model,
                        "source": "model"}
            fallback = "The model's answer did not name a valid option, so the top-ranked option is shown."
        except OpenRouterError as e:
            fallback = "The model was unavailable (%s), so the top-ranked option is shown." % str(e)[:120]
    else:
        fallback = "The model is turned off, so the top-ranked option is shown."

    chosen = cands[0]
    return {"suggestion_status": status_for(chosen), "suggestion": chosen, "reason": fallback,
            "model": None, "source": "rules"}


def same_option(a: Optional[Dict[str, Any]], b: Optional[Dict[str, Any]]) -> bool:
    """Two options put the same people on the same flights."""
    if not a or not b:
        return a is b
    key = lambda o: sorted((l["flight_no"], l["adults"], l["children"]) for l in o["legs"])
    return key(a) == key(b)
