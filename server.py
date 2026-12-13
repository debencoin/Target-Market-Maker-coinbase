"""Local, authenticated execution limits. Python 3.10+."""
import hmac
import json
import os
import re
import sqlite3
import time
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlsplit

PRICE = re.compile(r"[0-9]{1,12}(?:\.[0-9]{1,12})?")


def positive(value):
    if not isinstance(value, str) or not PRICE.fullmatch(value) or Decimal(value) <= 0:
        raise ValueError("Use a positive decimal string")
    return Decimal(value)


def advance(plan, now):
    elapsed_ms = round(now * 1000) - round(plan["start"] * 1000)
    ticks = max(0, elapsed_ms // (1000 * plan["interval"]))
    distance = ticks * Decimal(plan["step"])
    limits = {}
    for side in ("max_buy", "min_sell"):
        current = Decimal(plan[side])
        target = Decimal(plan["target_" + side])
        move = min(distance, abs(target - current))
        limits[side] = format(current + (move if target > current else -move), "f")
    return limits


def configure(data, previous, now):
    fields = {"step", "interval", "target_max_buy", "target_min_sell"}
    if previous is None:
        fields.update(("max_buy", "min_sell"))
    if not isinstance(data, dict) or set(data) != fields:
        raise ValueError("Expected " + ", ".join(sorted(fields)))
    plan = dict(data)
    if previous:
        plan.update(advance(previous, now))
    if type(plan["interval"]) is not int or not 1 <= plan["interval"] <= 86400:
        raise ValueError("interval must be 1 to 86400 whole seconds")
    positive(plan["step"])
    for prefix in ("", "target_"):
        if positive(plan[prefix + "max_buy"]) >= positive(plan[prefix + "min_sell"]):
            raise ValueError("Buy ceiling must be below sell floor")
    return dict(plan, start=now)


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_request(self, code="-", size="-"):
        self.log_message("%s status=%s", self.command, code)

    def reply(self, status, data):
        raw = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def handle_plan(self):
        path = urlsplit(self.path).path
        if path == "/health" and self.command == "GET":
            return self.reply(200, {"ok": True})
        if not hmac.compare_digest(self.headers.get("Authorization", "").encode(), self.server.auth):
            return self.reply(401, {"error": "Unauthorized"})
        match = re.fullmatch(r"/limits/([A-Z0-9]{2,16}-USDC)", path)
        if not match:
            return self.reply(404, {"error": "Expected /limits/ZEC-USDC or another USDC pair"})
        pair = match[1]
        db = self.server.db
        try:
            data = None
            if self.command == "PUT":
                size = int(self.headers.get("Content-Length", 0))
                if not 1 <= size <= 4096:
                    return self.reply(413, {"error": "Expected 1 to 4096 bytes"})
                data = json.loads(self.rfile.read(size))
            ms = time.time_ns() // 1000000
            now = ms / 1000
            with db:
                row = db.execute("SELECT plan FROM plans WHERE pair=?", (pair,)).fetchone()
                plan = json.loads(row[0]) if row else None
                if self.command == "DELETE":
                    db.execute("DELETE FROM plans WHERE pair=?", (pair,))
                    result = {"pair": pair, "enabled": False}
                else:
                    if self.command == "PUT":
                        plan = configure(data, plan, now)
                        db.execute("INSERT OR REPLACE INTO plans VALUES (?,?)", (pair, json.dumps(plan)))
                    if plan is None:
                        return self.reply(404, {"error": "No active plan"})
                    result = dict(pair=pair, as_of=now, as_of_ms=ms, plan=plan, **advance(plan, now))
            self.reply(200, result)
        except (ValueError, RecursionError) as exc:
            self.reply(400, {"error": str(exc)})
        except sqlite3.Error:
            self.reply(503, {"error": "State unavailable"})

    do_GET = do_PUT = do_DELETE = handle_plan


def make_server(token, filename, port=8080):
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token):
        raise ValueError("Set STEPPER_TOKEN to a random 32–128 character URL-safe token")
    server = HTTPServer(("127.0.0.1", port), Handler)
    server.auth = ("Bearer " + token).encode()
    server.db = sqlite3.connect(filename, check_same_thread=False)
    server.db.execute("CREATE TABLE IF NOT EXISTS plans(pair TEXT PRIMARY KEY, plan TEXT NOT NULL)")
    return server


if __name__ == "__main__":
    os.umask(0o077)
    with make_server(os.getenv("STEPPER_TOKEN", ""), os.getenv("STEPPER_DB", "plans.sqlite3"),
                     int(os.getenv("PORT", "8080"))) as server:
        try:
            server.serve_forever()
        finally:
            server.db.close()
