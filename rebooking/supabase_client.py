"""Minimal Supabase REST (PostgREST) client using only the standard library.

Reads SUPABASE_URL and SUPABASE_SECRET_KEY from the environment or from a
.env file at the repository root. The key is only ever sent as a request
header to SUPABASE_URL and is never printed.
"""

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent


class SupabaseError(RuntimeError):
    pass


def load_env(path: Optional[Path] = None) -> None:
    """Load KEY=VALUE lines from .env into os.environ (existing vars win)."""
    path = path or REPO_ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


class Supabase:
    def __init__(self, url: Optional[str] = None, key: Optional[str] = None):
        load_env()
        self.url = (url or os.environ.get("SUPABASE_URL", "")).rstrip("/")
        self._key = key or os.environ.get("SUPABASE_SECRET_KEY", "")
        if not self.url or not self._key:
            raise SupabaseError(
                "SUPABASE_URL and SUPABASE_SECRET_KEY must be set (in .env or the environment)."
            )

    def _headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        headers = {
            "apikey": self._key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "storm-rebooking-assistant",
        }
        # Legacy JWT keys also need a Bearer header; new sb_secret_ keys do not.
        if self._key.startswith("eyJ"):
            headers["Authorization"] = "Bearer " + self._key
        headers.update(extra or {})
        return headers

    def _request(self, method: str, table: str, params=None, body=None, headers=None) -> Any:
        query = urllib.parse.urlencode(params or [], safe=",.():*")
        url = "%s/rest/v1/%s%s" % (self.url, table, "?" + query if query else "")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers=self._headers(headers))
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")
            if e.code == 526 or "hibernation" in detail:
                raise SupabaseError(
                    "Supabase project appears to be paused. Restore it from the Supabase dashboard, then retry."
                ) from None
            if e.code == 404 and ("PGRST205" in detail or "PGRST202" in detail):
                raise SupabaseError(
                    "'%s' does not exist yet. Run the SQL files in sql/ in the Supabase SQL Editor first." % table
                ) from None
            raise SupabaseError("%s %s failed (%s): %s" % (method, table, e.code, detail[:500])) from None
        except urllib.error.URLError as e:
            raise SupabaseError("Could not reach Supabase: %s" % e.reason) from None
        return json.loads(raw) if raw else None

    def select(self, table: str, filters: Optional[List] = None, order: Optional[str] = None,
               select: str = "*") -> List[Dict[str, Any]]:
        params = [("select", select)] + list(filters or [])
        if order:
            params.append(("order", order))
        return self._request("GET", table, params=params) or []

    def rpc(self, function: str, params: Dict[str, Any]) -> Any:
        """Call a Postgres function exposed by PostgREST (POST /rest/v1/rpc/<name>)."""
        return self._request("POST", "rpc/" + function, body=params)

    def delete(self, table: str, filters: List) -> None:
        if not filters:
            raise SupabaseError("Refusing to delete without a filter.")
        self._request("DELETE", table, params=list(filters), headers={"Prefer": "return=minimal"})

    def upsert(self, table: str, rows: List[Dict[str, Any]], on_conflict: str) -> None:
        for i in range(0, len(rows), 500):
            self._request(
                "POST", table,
                params=[("on_conflict", on_conflict)],
                body=rows[i:i + 500],
                headers={"Prefer": "resolution=merge-duplicates,return=minimal"},
            )
