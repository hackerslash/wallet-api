import random
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from wallet.service import InsufficientFunds, Wallet


class ConcurrencyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.wallet = Wallet(Path(directory.name) / "wallet.db")

    def run_together(self, count, operation):
        barrier = threading.Barrier(count)

        def worker(index):
            barrier.wait(timeout=10)
            return operation(index)

        with ThreadPoolExecutor(max_workers=count) as pool:
            return list(pool.map(worker, range(count)))

    def test_money_is_conserved(self):
        ids = [self.wallet.create_account(f"Owner {index}")["id"] for index in range(5)]
        for account_id in ids:
            self.wallet.deposit(account_id, 10000)

        def hammer(index):
            rng = random.Random(index)
            successes = {}
            refused = 0
            for _ in range(100):
                source, target = rng.sample(ids, 2)
                amount = rng.randint(1, 5000)
                try:
                    result = self.wallet.transfer(source, target, amount)
                except InsufficientFunds:
                    refused += 1
                else:
                    successes[result["transaction_id"]] = amount
            return successes, refused

        results = self.run_together(20, hammer)
        successes = {
            tx_id: amount for transfers, _ in results for tx_id, amount in transfers.items()
        }
        success_count = sum(len(transfers) for transfers, _ in results)
        refused_count = sum(refused for _, refused in results)
        ledger = [
            row for account_id in ids for row in self.wallet.list_transactions(account_id)
            if row["kind"] == "transfer" and row["to_account_id"] == account_id
        ]
        self.assertEqual(success_count + refused_count, 2000)
        self.assertEqual(len(ledger), success_count)
        self.assertEqual(sum(row["amount"] for row in ledger), sum(successes.values()))
        self.assertEqual({row["id"]: row["amount"] for row in ledger}, successes)
        self.assertEqual(self.wallet.total_balance(), 50000)
        self.assertEqual(self.wallet.total_balance(), self.wallet.total_deposited())
        for account_id in ids:
            self.assertGreaterEqual(self.wallet.get_account(account_id)["balance"], 0)
        print(f"Concurrent transfers: {success_count} successful, {refused_count} refused", flush=True)

    def test_no_double_spend(self):
        source = self.wallet.create_account("Source")["id"]
        target = self.wallet.create_account("Target")["id"]
        self.wallet.deposit(source, 100)

        def send(_):
            try:
                self.wallet.transfer(source, target, 30)
            except InsufficientFunds:
                return False
            return True

        results = self.run_together(10, send)
        self.assertEqual(results.count(True), 3)
        self.assertEqual(results.count(False), 7)
        self.assertEqual(self.wallet.get_account(source)["balance"], 10)
        self.assertEqual(self.wallet.get_account(target)["balance"], 90)
        self.assertEqual(self.wallet.total_balance(), self.wallet.total_deposited())
        print("Double spend: 3 successful, 7 refused", flush=True)

    def test_concurrent_idempotent_retries_move_money_once(self):
        source = self.wallet.create_account("Source")["id"]
        target = self.wallet.create_account("Target")["id"]
        self.wallet.deposit(source, 100)

        def send(_):
            return self.wallet.transfer(source, target, 30, "one-transfer")

        results = self.run_together(10, send)
        self.assertEqual(results, [results[0]] * 10)
        self.assertEqual(self.wallet.get_account(source)["balance"], 70)
        self.assertEqual(self.wallet.get_account(target)["balance"], 30)
        self.assertEqual(len(self.wallet.list_transactions(target)), 1)
        self.assertEqual(self.wallet.total_balance(), self.wallet.total_deposited())
        print("Concurrent retries: 10 identical responses, 1 transfer", flush=True)
