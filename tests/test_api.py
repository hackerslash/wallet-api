import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from wallet.api import make_server
from wallet.service import Wallet


class ApiTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        wallet = Wallet(Path(directory.name) / "wallet.db")
        server = make_server(wallet, "127.0.0.1", 0)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_port}"

    def request(self, path, body=None, *, key=None):
        headers = {}
        if body is not None:
            headers["Content-Type"] = "application/json"
            if not isinstance(body, bytes):
                body = json.dumps(body).encode()
        if key is not None:
            headers["Idempotency-Key"] = key
        request = Request(self.base + path, data=body, headers=headers)
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            self.assertEqual(response.headers.get_content_type(), "application/json")
            return response.status, response.read()

    def assert_error(self, result, status, code):
        self.assertEqual(result[0], status)
        payload = json.loads(result[1])
        self.assertEqual(set(payload), {"error"})
        self.assertEqual(set(payload["error"]), {"code", "message"})
        self.assertEqual(payload["error"]["code"], code)
        self.assertIsInstance(payload["error"]["message"], str)

    def create(self, owner):
        status, response = self.request("/accounts", {"owner": owner})
        self.assertEqual(status, 201)
        account = json.loads(response)
        self.assertEqual(account["owner"], owner)
        self.assertEqual(account["balance"], 0)
        return account["id"]

    def test_end_to_end(self):
        self.assertEqual(self.request("/health"), (200, b'{"status": "ok"}'))
        source, target = self.create("Asha"), self.create("Dev")
        deposits = f"/accounts/{source}/deposits"
        first = self.request(deposits, {"amount": 10000})
        self.assertEqual(first[0], 201)
        self.assertEqual(json.loads(first[1])["account"]["balance"], 10000)
        move = {"from_account_id": source, "to_account_id": target, "amount": 3000}
        success = self.request("/transfers", move)
        self.assertEqual(success[0], 201)
        self.assertEqual(json.loads(success[1])["amount"], 3000)
        overdraw = self.request("/transfers", dict(move, amount=8000))
        self.assert_error(overdraw, 409, "INSUFFICIENT_FUNDS")
        for account_id, balance in ((source, 7000), (target, 3000)):
            status, response = self.request(f"/accounts/{account_id}")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(response)["balance"], balance)
        status, response = self.request(f"/accounts/{source}/transactions")
        self.assertEqual(status, 200)
        self.assertEqual([row["kind"] for row in json.loads(response)], ["transfer", "deposit"])

    def test_invalid_requests_and_unknown_routes(self):
        self.assert_error(self.request("/accounts", b'{'), 400, "INVALID_REQUEST")
        self.assert_error(self.request("/accounts", b' ' * 10241), 400, "INVALID_REQUEST")
        self.assert_error(self.request("/accounts", {}), 400, "INVALID_REQUEST")
        self.assert_error(self.request("/accounts", {"owner": False}), 400, "INVALID_REQUEST")
        self.assert_error(self.request("/accounts/missing"), 404, "ACCOUNT_NOT_FOUND")
        self.assert_error(self.request("/missing"), 404, "NOT_FOUND")
        deposits = "/accounts/missing/deposits"
        self.assert_error(self.request(deposits, b'{"amount": 10.5}'), 400, "INVALID_AMOUNT")
        self.assert_error(self.request(deposits, {"amount": True}), 400, "INVALID_AMOUNT")

    def test_idempotency_header_replays_success_and_refusal(self):
        source, target = self.create("Asha"), self.create("Dev")
        deposits = f"/accounts/{source}/deposits"
        deposit = self.request(deposits, {"amount": 3000}, key="deposit")
        self.assertEqual(deposit[0], 201)
        self.assertEqual(self.request(deposits, {"amount": 3000}, key="deposit"), deposit)
        move = {"from_account_id": source, "to_account_id": target, "amount": 5000}
        refused = self.request("/transfers", move, key="refusal")
        self.assert_error(refused, 409, "INSUFFICIENT_FUNDS")
        self.assertEqual(self.request(deposits, {"amount": 3000})[0], 201)
        reordered = dict(reversed(list(move.items())))
        self.assertEqual(self.request("/transfers", reordered, key="refusal"), refused)
        self.assert_error(
            self.request("/transfers", dict(move, amount=5001), key="refusal"),
            422,
            "IDEMPOTENCY_KEY_REUSED",
        )
        success = self.request("/transfers", move, key="transfer")
        self.assertEqual(success[0], 201)
        self.assertEqual(self.request("/transfers", reordered, key="transfer"), success)
