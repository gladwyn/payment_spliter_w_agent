import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path

from app import create_server


class ExpensesTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.server = create_server("127.0.0.1", 0, str(Path(folder.name) / "test.db"))
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.ana, self.ben, self.cy = (
            self.call("POST", "/api/people", {"name": name})[1]["id"] for name in ("Ana", "Ben", "Cy")
        )
        self.everyone = [self.ana, self.ben, self.cy]

    def call(self, method, path, body=None):
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        self.addCleanup(connection.close)
        connection.request(method, path, None if body is None else json.dumps(body))
        response = connection.getresponse()
        return response.status, json.loads(response.read())

    def spend(self, amount_cents, paid_by, shared_by, description="Dinner"):
        return self.call("POST", "/api/expenses", {
            "description": description, "amount_cents": amount_cents,
            "paid_by": paid_by, "shared_by": shared_by,
        })

    def group(self):
        status, body = self.call("GET", "/api/group")
        self.assertEqual(status, 200)
        return body

    def balances(self):
        return [person["balance_cents"] for person in self.group()["people"]]

    def test_health(self):
        self.assertEqual(self.call("GET", "/health"), (200, {"status": "ok"}))

    def test_only_sharers_are_charged(self):
        self.assertEqual(self.spend(3000, self.ana, [self.ana, self.ben])[0], 201)
        self.assertEqual(self.balances(), [1500, -1500, 0])

    def test_uneven_split_loses_no_cents(self):
        self.spend(1000, self.ana, self.everyone)
        self.assertEqual(self.balances(), [666, -333, -333])

    def test_payments_settle_every_balance(self):
        self.spend(10001, self.ana, self.everyone)
        self.spend(4550, self.ben, [self.ben, self.cy])
        self.spend(799, self.cy, [self.ana])
        group = self.group()
        left = {person["id"]: person["balance_cents"] for person in group["people"]}
        self.assertTrue(group["payments"])
        for payment in group["payments"]:
            self.assertGreater(payment["amount_cents"], 0)
            left[payment["from"]] += payment["amount_cents"]
            left[payment["to"]] -= payment["amount_cents"]
        self.assertEqual(set(left.values()), {0})

    def test_invalid_names(self):
        for name, expected in ((" ", 400), (None, 400), ("x" * 51, 400), (" ana ", 409)):
            with self.subTest(name=name):
                status, body = self.call("POST", "/api/people", {"name": name})
                self.assertEqual(status, expected)
                self.assertTrue(body["error"])
        self.assertEqual(len(self.group()["people"]), 3)

    def test_invalid_costs_save_nothing(self):
        for amount, payer, sharers, description in (
            (0, self.ana, self.everyone, "Taxi"),
            (-5, self.ana, self.everyone, "Taxi"),
            (12.5, self.ana, self.everyone, "Taxi"),
            (100, 999, self.everyone, "Taxi"),
            (100, self.ana, [999], "Taxi"),
            (100, self.ana, [], "Taxi"),
            (100, self.ana, [self.ben, self.ben], "Taxi"),
            (100, self.ana, self.everyone, "  "),
        ):
            with self.subTest(amount=amount, payer=payer, sharers=sharers, description=description):
                status, body = self.spend(amount, payer, sharers, description)
                self.assertEqual(status, 400)
                self.assertTrue(body["error"])
        self.assertEqual(self.group()["expenses"], [])

    def test_deleting_a_cost_undoes_it(self):
        _, created = self.spend(3000, self.ana, self.everyone)
        path = f"/api/expenses/{created['id']}"
        self.assertEqual(self.call("DELETE", path), (200, {"deleted": created["id"]}))
        self.assertEqual(self.balances(), [0, 0, 0])
        self.assertEqual(self.call("DELETE", path)[0], 404)


if __name__ == "__main__":
    unittest.main()
