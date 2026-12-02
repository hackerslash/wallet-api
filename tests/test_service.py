import tempfile
import unittest
from pathlib import Path

from wallet.service import (
    MAX_AMOUNT, IdempotencyConflict, InsufficientFunds, NotFound, ValidationError, Wallet,
)


class ServiceTests(unittest.TestCase):
    def setUp(self):
        directory = self.enter_temp_directory()
        self.path = Path(directory) / "wallet.db"
        self.wallet = Wallet(self.path)
        self.asha = self.wallet.create_account("Asha")["id"]
        self.dev = self.wallet.create_account("Dev")["id"]
        self.addCleanup(self.check_invariant)

    def enter_temp_directory(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return directory.name

    def check_invariant(self):
        self.assertEqual(self.wallet.total_balance(), self.wallet.total_deposited())

    def test_transfer_succeeds(self):
        self.wallet.deposit(self.asha, 10000)
        result = self.wallet.transfer(self.asha, self.dev, 3000)
        self.assertEqual(result["from_account"]["balance"], 7000)
        self.assertEqual(result["to_account"]["balance"], 3000)
        ledger = self.wallet.list_transactions(self.dev)
        self.assertEqual(len(ledger), 1)
        self.assertEqual(ledger[0]["id"], result["transaction_id"])
        self.assertEqual(ledger[0]["kind"], "transfer")

    def test_transfer_refused(self):
        self.wallet.deposit(self.asha, 3000)
        with self.assertRaises(InsufficientFunds):
            self.wallet.transfer(self.asha, self.dev, 5000)
        self.assertEqual(self.wallet.get_account(self.asha)["balance"], 3000)
        self.assertEqual(self.wallet.get_account(self.dev)["balance"], 0)
        self.assertEqual(self.wallet.list_transactions(self.dev), [])

    def test_exact_balance_is_allowed(self):
        self.wallet.deposit(self.asha, 3000)
        result = self.wallet.transfer(self.asha, self.dev, 3000)
        self.assertEqual(result["from_account"]["balance"], 0)

    def test_validation(self):
        for amount in (0, -5, 10.5, "100", True, MAX_AMOUNT + 1):
            with self.subTest(amount=amount):
                with self.assertRaises(ValidationError) as error:
                    self.wallet.deposit(self.asha, amount)
                self.assertEqual(error.exception.code, "INVALID_AMOUNT")
                with self.assertRaises(ValidationError):
                    self.wallet.transfer(self.asha, self.dev, amount)
        with self.assertRaises(ValidationError) as error:
            self.wallet.transfer(self.asha, self.asha, 1)
        self.assertEqual(error.exception.code, "SAME_ACCOUNT")
        for owner in ("", "x" * 101, None):
            with self.assertRaises(ValidationError):
                self.wallet.create_account(owner)
        with self.assertRaises(NotFound):
            self.wallet.transfer(self.asha, "unknown", 1)
        with self.assertRaises(NotFound):
            self.wallet.deposit("unknown", 1)

    def test_idempotent_transfer_replays_original_result(self):
        self.wallet.deposit(self.asha, 10000)
        first = self.wallet.transfer(self.asha, self.dev, 3000, "transfer")
        self.wallet.deposit(self.dev, 1)
        retry = self.wallet.transfer(self.asha, self.dev, 3000, "transfer")
        self.assertEqual(retry, first)
        self.assertEqual(self.wallet.get_account(self.asha)["balance"], 7000)
        self.assertEqual(self.wallet.get_account(self.dev)["balance"], 3001)
        rows = self.wallet.list_transactions(self.dev)
        self.assertEqual([row["kind"] for row in rows], ["deposit", "transfer"])

    def test_idempotency_conflict(self):
        self.wallet.deposit(self.asha, 10000)
        self.wallet.transfer(self.asha, self.dev, 3000, "used")
        with self.assertRaises(IdempotencyConflict):
            self.wallet.transfer(self.asha, self.dev, 3001, "used")
        with self.assertRaises(IdempotencyConflict):
            self.wallet.deposit(self.asha, 3000, "used")
        self.assertEqual(self.wallet.get_account(self.asha)["balance"], 7000)

    def test_idempotent_refusal_survives_top_up(self):
        self.wallet.deposit(self.asha, 3000)
        with self.assertRaises(InsufficientFunds) as first:
            self.wallet.transfer(self.asha, self.dev, 5000, "refused")
        self.wallet.deposit(self.asha, 3000)
        with self.assertRaises(InsufficientFunds) as retry:
            self.wallet.transfer(self.asha, self.dev, 5000, "refused")
        self.assertEqual(str(first.exception), str(retry.exception))
        self.assertEqual(self.wallet.list_transactions(self.dev), [])
        result = self.wallet.transfer(self.asha, self.dev, 5000, "new")
        self.assertEqual(result["from_account"]["balance"], 1000)

    def test_idempotent_deposit_and_validation(self):
        with self.assertRaises(ValidationError):
            self.wallet.deposit(self.asha, False, "deposit")
        with self.assertRaises(ValidationError):
            self.wallet.deposit(self.asha, 1, "k" * 101)
        first = self.wallet.deposit(self.asha, 3000, "deposit")
        retry = self.wallet.deposit(self.asha, 3000, "deposit")
        self.assertEqual(retry, first)
        self.assertEqual(len(self.wallet.list_transactions(self.asha)), 1)
        with self.assertRaises(IdempotencyConflict):
            self.wallet.deposit(self.dev, 3000, "deposit")

    def test_survives_reopen(self):
        deposit = self.wallet.deposit(self.asha, 8000, "funding")
        self.wallet.transfer(self.asha, self.dev, 3000)
        ids = (self.asha, self.dev)
        balances = [self.wallet.get_account(account_id) for account_id in ids]
        ledger = [self.wallet.list_transactions(account_id) for account_id in ids]
        del self.wallet
        self.wallet = Wallet(self.path)
        self.assertEqual([self.wallet.get_account(account_id) for account_id in ids], balances)
        self.assertEqual([self.wallet.list_transactions(account_id) for account_id in ids], ledger)
        self.assertEqual(self.wallet.deposit(self.asha, 8000, "funding"), deposit)
