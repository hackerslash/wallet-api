import json
import logging
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from .service import IdempotencyConflict, InsufficientFunds, NotFound, ValidationError

MAX_BODY = 10 * 1024
ACCOUNT_ROUTE = re.compile(r"/accounts/([^/]+)(?:/(deposits|transactions))?")
ERROR_STATUS = {
    ValidationError: 400,
    NotFound: 404,
    InsufficientFunds: 409,
    IdempotencyConflict: 422,
}
NON_INTEGER_NUMBER = object()


def reject_constant(value):
    raise ValueError(f"{value} is not a JSON number")


class WalletHandler(BaseHTTPRequestHandler):
    @property
    def wallet(self):
        return self.server.wallet

    def log_message(self, format, *args):
        pass

    def respond(self, status, body):
        payload = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def error(self, status, code, message):
        self.respond(status, {"error": {"code": code, "message": message}})

    def send_error(self, code, message=None, explain=None):
        if code == 501:
            self.error(404, "NOT_FOUND", "Route does not exist.")
        else:
            self.error(code, "INVALID_REQUEST", "Invalid HTTP request.")

    def read_object(self, *fields):
        lengths = self.headers.get_all("Content-Length", [])
        if (
            len(lengths) != 1
            or not re.fullmatch(r"[0-9]{1,20}", lengths[0])
            or "Transfer-Encoding" in self.headers
        ):
            raise ValidationError("A valid Content-Length is required.")
        length = int(lengths[0])
        if length > MAX_BODY:
            raise ValidationError("JSON body exceeds 10 KB.")
        raw = self.rfile.read(length)
        try:
            if len(raw) != length:
                raise ValueError("Incomplete body")
            body = json.loads(
                raw.decode("utf-8"),
                parse_float=lambda _: NON_INTEGER_NUMBER,
                parse_constant=reject_constant,
            )
            if isinstance(body, dict):
                for value in body.values():
                    if isinstance(value, str):
                        value.encode("utf-8")
        except (ValueError, RecursionError):
            raise ValidationError("Body must be valid UTF-8 JSON.") from None
        if not isinstance(body, dict) or body.keys() != set(fields):
            raise ValidationError(f"Expected a JSON object with these fields: {', '.join(fields)}.")
        return body

    def dispatch(self):
        try:
            status, response = self.route()
        except tuple(ERROR_STATUS) as error:
            self.error(ERROR_STATUS[type(error)], error.code, str(error))
        except Exception:
            logging.exception("Unexpected wallet error")
            self.error(500, "INTERNAL", "An unexpected error occurred.")
        else:
            self.respond(status, response)

    def route(self):
        try:
            path = urlsplit(self.path).path
        except ValueError:
            raise ValidationError("Invalid request path.") from None
        match = ACCOUNT_ROUTE.fullmatch(path)
        if self.command == "GET":
            if path == "/health":
                return 200, {"status": "ok"}
            if match:
                account_id, action = match.groups()
                if action is None:
                    return 200, self.wallet.get_account(account_id)
                if action == "transactions":
                    return 200, self.wallet.list_transactions(account_id)
        if self.command == "POST":
            key = self.headers.get("Idempotency-Key")
            if path == "/accounts":
                body = self.read_object("owner")
                return 201, self.wallet.create_account(body["owner"])
            if match and match[2] == "deposits":
                body = self.read_object("amount")
                return 201, self.wallet.deposit(match[1], body["amount"], key)
            if path == "/transfers":
                body = self.read_object("from_account_id", "to_account_id", "amount")
                return 201, self.wallet.transfer(
                    body["from_account_id"], body["to_account_id"], body["amount"], key,
                )
        return 404, {"error": {"code": "NOT_FOUND", "message": "Route does not exist."}}

    do_GET = dispatch
    do_POST = dispatch


def make_server(wallet, host, port):
    server = ThreadingHTTPServer((host, port), WalletHandler)
    server.wallet = wallet
    return server
