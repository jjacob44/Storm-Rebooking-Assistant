#!/usr/bin/env python3
"""Run the agent rebooking page locally.

    python3 serve.py                 # http://localhost:8000
    python3 serve.py --port 8080
    python3 serve.py --no-ai         # skip the model; top-ranked option, marked "rules"
    python3 serve.py --no-warm       # don't pre-fill model suggestions in the background

The page and its JSON API are served by this one process. Everything is read
from and written to Supabase, using the values in .env.
"""

import argparse
import json
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from rebooking.agent_service import AgentService, ConfirmRejected
from rebooking.openrouter_client import OpenRouter, OpenRouterError
from rebooking.supabase_client import Supabase, SupabaseError

PAGE = Path(__file__).resolve().parent / "web" / "index.html"
BOOKING_RE = re.compile(r"^/api/bookings/([A-Za-z0-9_-]+)(/seats|/confirm)?$")


def make_handler(service: AgentService):
    class Handler(BaseHTTPRequestHandler):
        server_version = "StormRebooking/1.0"

        def log_message(self, fmt, *args):
            sys.stderr.write("%s %s\n" % (self.command, self.path))

        def _send(self, code, payload, content_type="application/json"):
            body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _guard(self, fn):
            try:
                fn()
            except ConfirmRejected as e:
                self._send(409, {"ok": False, "error": e.code, "message": e.message, "details": e.details})
            except KeyError as e:
                self._send(404, {"ok": False, "error": "not_found", "message": "No booking %s." % e})
            except SupabaseError as e:
                self._send(502, {"ok": False, "error": "supabase", "message": str(e)})
            except Exception as e:  # never leave the page hanging
                self._send(500, {"ok": False, "error": "server", "message": str(e)})

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            if path == "/api/bookings":
                return self._guard(lambda: self._send(200, {"bookings": service.list_rows()}))
            m = BOOKING_RE.match(path)
            if m and m.group(2) is None:
                return self._guard(lambda: self._send(200, service.detail(m.group(1))))
            if m and m.group(2) == "/seats":
                return self._guard(lambda: self._send(200, {"legs": service.live_seats(m.group(1))}))
            self._send(404, {"ok": False, "error": "not_found"})

        def do_POST(self):
            m = BOOKING_RE.match(self.path.split("?", 1)[0])
            if not (m and m.group(2) == "/confirm"):
                return self._send(404, {"ok": False, "error": "not_found"})
            length = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return self._send(400, {"ok": False, "error": "bad_json"})
            self._guard(lambda: self._send(
                200, service.confirm(m.group(1), body.get("legs"), body.get("agent"))))

    return Handler


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--no-ai", action="store_true", help="don't call the OpenRouter model")
    ap.add_argument("--no-warm", action="store_true", help="don't pre-fill suggestions in the background")
    args = ap.parse_args()

    try:
        db = Supabase()
    except SupabaseError as e:
        sys.exit("Error: %s" % e)
    client = None
    if not args.no_ai:
        try:
            client = OpenRouter()
        except OpenRouterError as e:
            print("Model off: %s" % e, file=sys.stderr)
    service = AgentService(db, client)

    stop = threading.Event()
    if client is not None and not args.no_warm:
        threading.Thread(target=service.warm, args=(stop,), daemon=True).start()

    httpd = ThreadingHTTPServer((args.host, args.port), make_handler(service))
    print("Agent rebooking page: http://%s:%d  (model: %s)" % (
        "localhost" if args.host == "127.0.0.1" else args.host, args.port,
        client.model if client else "off"))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        httpd.server_close()


if __name__ == "__main__":
    main()
