# Wallet API

A small Python 3.10+ HTTP service for creating accounts, depositing paise and transferring money.
SQLite keeps account balances, a movement ledger and idempotency responses across restarts.

## Run it

```sh
python3 -m unittest -v
python3 -m wallet --port 8000
```

In a second terminal, run this curl walkthrough. It extracts the two IDs with Python's standard library. The output lines show the JSON body and HTTP status.

```sh
BASE=${BASE:-http://127.0.0.1:8000}
post() {
  curl -sS -w '\n%{http_code}\n' -H 'Content-Type: application/json' "$@"
}
account_id() {
  python3 -c 'import json, sys; print(json.loads(sys.stdin.readline())["id"])'
}

asha=$(post -d '{"owner":"Asha"}' "$BASE/accounts")
dev=$(post -d '{"owner":"Dev"}' "$BASE/accounts")
printf '%s\n' "$asha" "$dev"
a=$(printf '%s\n' "$asha" | account_id)
b=$(printf '%s\n' "$dev" | account_id)
post -d '{"amount":10000}' "$BASE/accounts/$a/deposits"

move() {
  amount=$1
  shift
  post -d "{\"from_account_id\":\"$a\",\"to_account_id\":\"$b\",\"amount\":$amount}" \
    "$@" "$BASE/transfers"
}
key="walkthrough-$a"
move 3000 -H "Idempotency-Key: $key"
move 8000
move 3000 -H "Idempotency-Key: $key"
```

## API

| Method | Path | JSON request fields | Success |
|---|---|---|---|
| POST | `/accounts` | `owner` | 201 account |
| GET | `/accounts/{id}` | | 200 account with balance |
| POST | `/accounts/{id}/deposits` | `amount` | 201 transaction ID and updated account |
| POST | `/transfers` | `from_account_id`, `to_account_id`, `amount` | 201 transaction ID, both updated accounts and amount |
| GET | `/accounts/{id}/transactions` | | 200 ledger rows, newest first |
| GET | `/health` | | 200 `{"status":"ok"}` |

POST requests take JSON objects with the listed fields and a 10 KB body limit. Deposits and transfers accept an optional `Idempotency-Key` up to 100 characters. Errors use `{"error":{"code":"…","message":"…"}}`.

| Status | Codes |
|---|---|
| 400 | `INVALID_REQUEST`, `INVALID_AMOUNT`, `SAME_ACCOUNT` |
| 404 | `ACCOUNT_NOT_FOUND`, `NOT_FOUND` |
| 409 | `INSUFFICIENT_FUNDS` |
| 422 | `IDEMPOTENCY_KEY_REUSED` |
| 500 | `INTERNAL` |

## How correctness is guaranteed

- Amounts are integer paise from 1 to 1,000,000,000 inclusive. The service rejects booleans, strings and fractional numbers.
- `BEGIN IMMEDIATE` takes SQLite's write lock before the operation. A conditional `UPDATE … WHERE balance >= amount` checks and debits in one statement. `CHECK (balance >= 0)` also protects the database.
- A successful movement, its append-only ledger row and any cached response commit together. A crash cannot persist only some of those writes.
- Deposits increase total balances and total deposits by the same amount. Transfers only redistribute balances. The tests check `sum(balances) == sum(deposits)`.

## How I checked my work

- Service tests cover successful, refused and exact-balance transfers, input validation, ledger ordering, idempotency and reopening the database.
- Concurrency tests reconcile 2,000 transfer attempts with ledger IDs and amounts, race ten debits against a 100-paise balance, and retry one idempotent transfer from ten threads.
- HTTP tests use a real server on an ephemeral port. They exercise the full flow, invalid bodies, missing routes and accounts, and identical replay bodies and statuses.

All 15 tests passed on five consecutive runs.

Every run also reported three successes and seven refusals in the double-spend test, and ten identical responses for one ledger entry in the concurrent retry test.

## Decisions and trade-offs

The standard library keeps setup to one command with no install. SQLite gives file persistence, and a single writer is acceptable for this exercise. An idempotency key remembers an insufficient-funds refusal so a retry cannot start moving money after a top-up. HTTP 409 expresses a conflict with the account's current balance. Random UUIDs make account IDs hard to guess.

## What I'd change

Move to Postgres with a double-entry ledger. A transfer would append one debit and one credit, with balances derived from or reconciled against those entries. Use `SELECT … FOR UPDATE` and lock accounts in ascending ID order to avoid deadlocks.

## Known limitations

The API listens on loopback and has no authentication. Anyone with access to the API can move money between known accounts. Idempotency keys are global and never expire. The service supports one currency, SQLite allows one writer at a time, and transaction lists have no pagination.

## How I used Codex

I wrote a detailed spec before involving Codex: stdlib only, SQLite, integer paise, an atomic conditional debit, idempotency stored in the same transaction, and the exact tests I wanted.
Codex proposed a short plan that followed the spec and built it. Its only addition was `tests/__init__.py` so test discovery works on Python 3.10.
I then checked the result myself: I broke the debit and locking on purpose to confirm the concurrency tests fail, and probed the HTTP layer with bad input.
That review led me to trim the README and clarify why `run_movement` returns the refusal instead of raising it.

## Time spent / where I stopped

30 minutes through implementation and local verification. Stopped after the documented HTTP walkthrough and the service, concurrency and API checks.
