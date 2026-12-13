"""Offline policy for a single spot lot. Never submits orders."""
import json
import time
from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR, localcontext
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler
import re
from server import positive

MAX_AGE_MS = 2000
STOP = D("0.90")
NET = D("1.005")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def get_limits(token, pair="ZEC-USDC", port=8080):
    if not re.fullmatch(r"[A-Z0-9]{2,16}-USDC", pair):
        raise ValueError("Invalid pair")
    req = Request(f"http://127.0.0.1:{int(port)}/limits/{pair}",
                  headers={"Authorization": "Bearer " + token})
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=0.25) as response:
            return json.load(response)
    except (OSError, ValueError):
        return None


def fresh(timestamp, now):
    return type(timestamp) is int and 0 <= now - timestamp <= MAX_AGE_MS


def assess(book, limits, *, entry=None, now_ms=None):
    """Evaluate a timestamped book and optional existing position on that pair."""
    now = time.time_ns() // 1000000 if now_ms is None else now_ms
    try:
        with localcontext() as ctx:
            ctx.prec = 64
            if not fresh(book["timestamp_ms"], now):
                return {"action": "pause", "reason": "stale book"}
            pair = book["pair"]
            if not re.fullmatch(r"[A-Z0-9]{2,16}-USDC", pair):
                raise ValueError()
            bid, ask = positive(book["bid"]), positive(book["ask"])
            if bid >= ask:
                raise ValueError()
            if entry is not None:
                cost = positive(entry)
                if bid <= cost * STOP:
                    return {"action": "paper_stop", "pair": pair, "bid": str(bid)}
            if not limits or limits["pair"] != pair or not fresh(limits["as_of_ms"], now):
                return {"action": "pause", "reason": "limits unavailable or stale"}
            ceiling, floor = positive(limits["max_buy"]), positive(limits["min_sell"])
            tick = positive(book["price_increment"])
            if ceiling >= floor or bid % tick or ask % tick:
                raise ValueError()
            fees = []
            for key in ("buy_fee_bps", "sell_fee_bps"):
                value = book[key]
                if type(value) is not int or not 0 <= value < 10000:
                    raise ValueError()
                fees.append(D(value) / 10000)
            buy = (min(ceiling, bid) / tick).to_integral_value(ROUND_FLOOR) * tick
            if entry is None:
                if buy <= 0:
                    raise ValueError()
                cost = buy
            required = cost * (1 + fees[0]) * NET / (1 - fees[1])
            sell = (max(floor, ask, required) / tick).to_integral_value(ROUND_CEILING) * tick
            result = {"action": "paper_quote", "pair": pair, "ask": format(sell, "f")}
            if entry is None:
                result["bid"] = format(buy, "f")
                result["action"] = "paper_entry_with_exit_plan"
            return result
    except (KeyError, TypeError, ValueError, ArithmeticError):
        return {"action": "pause", "reason": "invalid input"}
