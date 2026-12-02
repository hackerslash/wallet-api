from contextlib import closing, contextmanager
from datetime import datetime, timezone
from uuid import uuid4

from . import db

MAX_AMOUNT = 10_000_000_00
MAX_BALANCE = (1 << 63) - 1


class ValidationError(ValueError):
    code = "INVALID_REQUEST"

    def __init__(self, message, code=None):
        super().__init__(message)
        if code is not None:
            self.code = code


class NotFound(LookupError):
    code = "ACCOUNT_NOT_FOUND"


class InsufficientFunds(Exception):
    code = "INSUFFICIENT_FUNDS"


class IdempotencyConflict(Exception):
    code = "IDEMPOTENCY_KEY_REUSED"


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


@contextmanager
def write_transaction(path):
    with closing(db.connect(path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise


def validate_amount(amount):
    if type(amount) is not int or not 1 <= amount <= MAX_AMOUNT:
        raise ValidationError(
            f"Amount must be an integer between 1 and {MAX_AMOUNT} paise.",
            "INVALID_AMOUNT",
        )


def validate_account_id(account_id):
    if not isinstance(account_id, str) or not account_id:
        raise ValidationError("Account ID must be a non-empty string.")


def account(conn, account_id):
    row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if row is None:
        raise NotFound(f"Account {account_id} does not exist.")
    return dict(row)


def credit(conn, account_id, amount):
    result = conn.execute(
        "UPDATE accounts SET balance = balance + ? WHERE id = ? AND balance <= ?",
        (amount, account_id, MAX_BALANCE - amount),
    )
    if result.rowcount == 0:
        raise ValidationError("Resulting balance exceeds SQLite's integer range.", "INVALID_AMOUNT")


def record(conn, kind, from_id, to_id, amount):
    transaction_id = str(uuid4())
    conn.execute(
        """INSERT INTO transactions
           (id, kind, from_account_id, to_account_id, amount, created_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (transaction_id, kind, from_id, to_id, amount, now()),
    )
    return transaction_id


class Wallet:
    def __init__(self, path):
        self.path = path
        db.initialize(path)

    def create_account(self, owner):
        if not isinstance(owner, str) or not 1 <= len(owner) <= 100:
            raise ValidationError("Owner must be a string of 1 to 100 characters.")
        account_id = str(uuid4())
        with write_transaction(self.path) as conn:
            conn.execute(
                "INSERT INTO accounts (id, owner, created_at) VALUES (?, ?, ?)",
                (account_id, owner, now()),
            )
            return account(conn, account_id)

    def get_account(self, account_id):
        validate_account_id(account_id)
        with closing(db.connect(self.path)) as conn:
            return account(conn, account_id)

    def deposit(self, account_id, amount):
        validate_account_id(account_id)
        validate_amount(amount)
        with write_transaction(self.path) as conn:
            account(conn, account_id)
            credit(conn, account_id, amount)
            transaction_id = record(conn, "deposit", None, account_id, amount)
            return {"transaction_id": transaction_id, "account": account(conn, account_id)}

    def transfer(self, from_id, to_id, amount):
        validate_account_id(from_id)
        validate_account_id(to_id)
        validate_amount(amount)
        if from_id == to_id:
            raise ValidationError("Source and destination must differ.", "SAME_ACCOUNT")
        with write_transaction(self.path) as conn:
            account(conn, from_id)
            account(conn, to_id)
            # The database checks the available funds in the debit itself.
            debit = conn.execute(
                "UPDATE accounts SET balance = balance - ? WHERE id = ? AND balance >= ?",
                (amount, from_id, amount),
            )
            if debit.rowcount == 0:
                balance = account(conn, from_id)["balance"]
                raise InsufficientFunds(
                    f"Account {from_id} has {balance} paise; transfer needs {amount}."
                )
            credit(conn, to_id, amount)
            transaction_id = record(conn, "transfer", from_id, to_id, amount)
            return {
                "transaction_id": transaction_id,
                "from_account": account(conn, from_id),
                "to_account": account(conn, to_id),
                "amount": amount,
            }

    def list_transactions(self, account_id):
        validate_account_id(account_id)
        with closing(db.connect(self.path)) as conn:
            account(conn, account_id)
            rows = conn.execute(
                """SELECT * FROM transactions
                   WHERE from_account_id = ? OR to_account_id = ?
                   ORDER BY created_at DESC, rowid DESC""",
                (account_id, account_id),
            )
            return [dict(row) for row in rows]

    def total_balance(self):
        with closing(db.connect(self.path)) as conn:
            return sum(row[0] for row in conn.execute("SELECT balance FROM accounts"))

    def total_deposited(self):
        with closing(db.connect(self.path)) as conn:
            return sum(row[0] for row in conn.execute(
                "SELECT amount FROM transactions WHERE kind = 'deposit'"
            ))
