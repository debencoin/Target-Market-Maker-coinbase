import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from server import advance, configure, make_server
from paper import assess, get_limits

PLAN = dict(max_buy="99", min_sell="101", target_max_buy="100",
            target_min_sell="100.50", step="0.30", interval=10)


class Tests(unittest.TestCase):
    def test_steps_and_clipping(self):
        plan = configure(PLAN, None, 0)
        self.assertEqual(advance(plan, 9)["max_buy"], "99.00")
        self.assertEqual(advance(plan, 10)["min_sell"], "100.70")
        self.assertEqual(advance(plan, 100), dict(max_buy="100", min_sell="100.50"))

    def test_full_interval(self):
        plan = configure(PLAN, None, 0.999)
        self.assertEqual(advance(plan, 10.998)["max_buy"], "99.00")
        self.assertEqual(advance(plan, 10.999)["max_buy"], "99.30")

    def test_retarget(self):
        plan = configure(PLAN, None, 0)
        update = dict(target_max_buy="98", target_min_sell="102", step="0.10", interval=5)
        plan = configure(update, plan, 10)
        self.assertEqual(advance(plan, 15), dict(max_buy="99.20", min_sell="100.80"))

    def test_invalid(self):
        for change in (dict(interval=0), dict(step="NaN"), dict(target_min_sell="99")):
            with self.assertRaises(ValueError):
                configure(PLAN | change, None, 0)

    def test_http_and_restart(self):
        token = "t" * 32
        with tempfile.TemporaryDirectory() as folder:
            for run in range(2):
                with make_server(token, folder + "/state", 0) as server:
                    worker = threading.Thread(target=server.serve_forever, args=(0.01,))
                    worker.start()
                    def request(method, body=None, auth=token, pair="ZEC-USDC"):
                        conn = HTTPConnection(*server.server_address, timeout=3)
                        conn.request(method, "/limits/" + pair, json.dumps(body),
                                     {"Authorization": "Bearer " + auth})
                        response = conn.getresponse()
                        response.read()
                        conn.close()
                        return response.status
                    try:
                        if run == 0:
                            self.assertEqual(request("PUT", PLAN, auth="wrong"), 401)
                            self.assertEqual(request("PUT", PLAN), 200)
                            limits = get_limits(token, port=server.server_port)
                            self.assertEqual(limits["pair"], "ZEC-USDC")
                            self.assertIsInstance(limits["as_of_ms"], int)
                            self.assertEqual(request("GET", pair="BTC-USDC"), 404)
                        else:
                            self.assertEqual(request("GET"), 200)
                            self.assertEqual(request("DELETE"), 200)
                            self.assertEqual(request("GET"), 404)
                    finally:
                        server.shutdown()
                        worker.join()
                        server.db.close()



BOOK = dict(pair="ZEC-USDC", timestamp_ms=5000, bid="100", ask="100.01",
            price_increment="0.01", buy_fee_bps=10, sell_fee_bps=10)
LIMITS = dict(pair="ZEC-USDC", as_of_ms=5000, max_buy="99.999", min_sell="100.02")


class PolicyTests(unittest.TestCase):
    def test_costs(self):
        result = assess(BOOK, LIMITS, now_ms=5000)
        self.assertEqual(result["bid"], "99.99")
        self.assertEqual(result["ask"], "100.70")
        exit_plan = assess(BOOK, LIMITS, entry="100", now_ms=5000)
        self.assertNotIn("bid", exit_plan)
        self.assertEqual(exit_plan["ask"], "100.71")

    def test_rejections(self):
        for change in (dict(timestamp_ms=2999), dict(timestamp_ms=5001),
                       dict(sell_fee_bps=None), dict(bid="101"), dict(price_increment="0.03")):
            self.assertEqual(assess(BOOK | change, LIMITS, now_ms=5000)["action"], "pause")
        for limits in (None, LIMITS | dict(pair="BTC-USDC"), LIMITS | dict(as_of_ms=1)):
            self.assertEqual(assess(BOOK, limits, now_ms=5000)["action"], "pause")

    def test_stop_without_limits(self):
        self.assertEqual(assess(BOOK | dict(bid="90"), None, entry="100",
                                now_ms=5000)["action"], "paper_stop")
        self.assertEqual(assess(BOOK | dict(bid="90.01"), None, entry="100",
                                now_ms=5000)["action"], "pause")
