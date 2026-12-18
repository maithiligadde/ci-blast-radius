"""Smoke test: start the real shop and place the known order.

3 Green Tea must cost 150. The canary in step 5 places the same order.
"""

import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

from components.shop import app


class TestShop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        app.LOG["file"] = str(Path(cls.folder.name) / "orders.jsonl")
        app.Shop.log_message = lambda *args: None  # keep test output quiet
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), app.Shop)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.folder.cleanup()

    def get(self, path):
        try:
            with urlopen(self.url + path, timeout=5) as reply:
                return reply.status, json.loads(reply.read())
        except HTTPError as error:
            return error.code, json.loads(error.read())

    def test_health(self):
        self.assertEqual(self.get("/health"), (200, {"ok": True}))

    def test_known_order_costs_150(self):
        status, body = self.get("/order?name=Asha&item=green&quantity=3")
        self.assertEqual(status, 200)
        self.assertEqual(body["total"], 150)
        self.assertEqual(body["email"], "Hello Asha, your order: green tea x3: 150")

    def test_several_matches_ask_which_one(self):
        status, body = self.get("/order?item=tea")
        self.assertEqual((status, body["choices"]), (409, ["Green Tea", "Lemon Tea"]))

    def test_orders_are_logged_without_names(self):
        self.get("/order?name=Asha&item=Coffee&quantity=1")
        log = Path(app.LOG["file"]).read_text()
        self.assertIn('"item": "Coffee"', log)
        self.assertNotIn("Asha", log)
