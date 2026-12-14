"""Ask the OpenRouter model to explain a booking's already-checked options.

The rule engine decides what is eligible. The model only receives options
that passed every check, and is told not to add, drop or change any.
"""

import json
from typing import Any, Dict, Optional

from .openrouter_client import OpenRouter, OpenRouterError

SYSTEM_PROMPT = """You help Southwest contact center agents rebook passengers whose flights were \
cancelled by the November 2026 Denver snowstorm. You receive one booking and the rebooking \
options that have ALREADY passed every eligibility check, ranked best first.

Write a short briefing for the agent, in plain text (no markdown tables), under 150 words:
- Lead with the recommended option (normally option 1) and why it ranks first.
- Mention how the party is seated or split, and confirm every child stays with an adult.
- Flag delays, weather risk, or anything in the agent note the agent should raise.
- End with the fare treatment and, if present, the note to record.

Rules: use only the options given. Never invent flights, times, seats or prices, never add or \
remove options, and never promise anything to the customer. The agent confirms everything. \
If there are no options, say the booking goes to Revenue Management for manual review."""


def _payload(result: Dict[str, Any]) -> Dict[str, Any]:
    # Send only what the model needs; the passenger name is left out.
    return {k: v for k, v in result.items() if k != "lead_passenger_name"}


def summarize(result: Dict[str, Any], client: Optional[OpenRouter] = None) -> str:
    client = client or OpenRouter()
    prompt = "Booking and checked options (JSON):\n" + json.dumps(_payload(result), indent=2)
    return client.chat(prompt, system=SYSTEM_PROMPT, temperature=0.2, max_tokens=4000,
                       reasoning={"effort": "low"}).strip()


__all__ = ["summarize", "OpenRouter", "OpenRouterError"]
