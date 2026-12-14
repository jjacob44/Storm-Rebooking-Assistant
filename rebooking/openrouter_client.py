"""Minimal OpenRouter chat client using only the standard library.

Reads OPENROUTER_API_KEY and OPENROUTER_MODEL (a free model id, such as one
ending in ":free") from the environment or the repository's .env file. The
key is only sent as a request header to OpenRouter and is never printed.

Example:
    from rebooking.openrouter_client import OpenRouter
    reply = OpenRouter().chat("Summarise these rebooking options: ...")
"""

import json
import os
import urllib.error
import urllib.request
from typing import Dict, List, Optional

from .supabase_client import load_env

API_URL = "https://openrouter.ai/api/v1/chat/completions"


class OpenRouterError(RuntimeError):
    pass


class OpenRouter:
    def __init__(self, api_key: Optional[str] = None, model: Optional[str] = None):
        load_env()
        self._key = api_key or os.environ.get("OPENROUTER_API_KEY", "")
        self.model = model or os.environ.get("OPENROUTER_MODEL", "")
        if not self._key or not self.model:
            raise OpenRouterError(
                "OPENROUTER_API_KEY and OPENROUTER_MODEL must be set (in .env or the environment)."
            )

    def complete(self, messages: List[Dict[str, str]], temperature: float = 0.2,
                 max_tokens: Optional[int] = None, reasoning: Optional[Dict] = None) -> str:
        """Send chat messages ([{"role": ..., "content": ...}]) and return the reply text.

        reasoning is passed through for thinking models, e.g. {"effort": "low"}.
        """
        body = {"model": self.model, "messages": messages, "temperature": temperature}
        if max_tokens:
            body["max_tokens"] = max_tokens
        if reasoning:
            body["reasoning"] = reasoning
        req = urllib.request.Request(
            API_URL,
            data=json.dumps(body).encode(),
            method="POST",
            headers={
                "Authorization": "Bearer " + self._key,
                "Content-Type": "application/json",
                "X-Title": "Storm Rebooking Assistant",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read())
        except urllib.error.HTTPError as e:
            raise OpenRouterError("OpenRouter request failed (%s): %s"
                                  % (e.code, e.read().decode(errors="replace")[:500])) from None
        except urllib.error.URLError as e:
            raise OpenRouterError("Could not reach OpenRouter: %s" % e.reason) from None
        if "error" in data:
            raise OpenRouterError("OpenRouter error: %s" % data["error"])
        try:
            choice = data["choices"][0]
            content = choice["message"].get("content")
        except (KeyError, IndexError):
            raise OpenRouterError("Unexpected OpenRouter response: %s" % str(data)[:500]) from None
        if not content:
            raise OpenRouterError(
                "Model returned no text (finish_reason=%s). A thinking model may have used the "
                "whole token budget; raise max_tokens or lower reasoning effort."
                % choice.get("finish_reason"))
        return content

    def chat(self, prompt: str, system: Optional[str] = None, **kwargs) -> str:
        """Convenience wrapper for a single user prompt."""
        messages = [{"role": "system", "content": system}] if system else []
        messages.append({"role": "user", "content": prompt})
        return self.complete(messages, **kwargs)
