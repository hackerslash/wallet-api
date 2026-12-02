# 💰 Wallet API

[![CI](https://github.com/hackerslash/wallet-api/actions/workflows/ci.yml/badge.svg)](https://github.com/hackerslash/wallet-api/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)
![Storage](https://img.shields.io/badge/storage-SQLite-003B57)

A small HTTP wallet service. Accounts hold an integer balance in paise; money moves by deposit and transfer, never below zero. Standard library only, SQLite on disk, idempotent writes.

## Run it

```sh
python3 -m unittest -v          # 15 tests
python3 -m wallet --port 8000   # serves on 127.0.0.1, data in wallet.db
```

```sh
B=http://127.0.0.1:8000
a=$(curl -s -d '{"owner":"Asha"}' $B/accounts | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])')
b=$(curl -s -d '{"owner":"Dev"}'  $B/accounts | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])')
curl -s -d '{"amount":10000}' $B/accounts/$a/deposits
curl -s -H 'Idempotency-Key: t1' -d "{\"from_account_id\":\"$a\",\"to_account_id\":\"$b\",\"amount\":3000}" $B/transfers  # 201
curl -s -H 'Idempotency-Key: t1' -d "{\"from_account_id\":\"$a\",\"to_account_id\":\"$b\",\"amount\":3000}" $B/transfers  # same 201, no second move
curl -s -d "{\"from_account_id\":\"$a\",\"to_account_id\":\"$b\",\"amount\":8000}" $B/transfers                           # 409 INSUFFICIENT_FUNDS
curl -s $B/accounts/$a                                                                                                      # balance 7000
```

## API

| Method | Path | Body | Success |
|---|---|---|---|
| POST | `/accounts` | `owner` | 201 account |
| GET | `/accounts/{id}` | | 200 account with balance |
| POST | `/accounts/{id}/deposits` | `amount` | 201 transaction + account |
| POST | `/transfers` | `from_account_id`, `to_account_id`, `amount` | 201 transaction + both accounts |
| GET | `/accounts/{id}/transactions` | | 200 ledger, newest first |
| GET | `/health` | | 200 |

Deposits and transfers take an optional `Idempotency-Key` header (≤100 chars). Errors are `{"error":{"code","message"}}`: 400 `INVALID_REQUEST`/`INVALID_AMOUNT`/`SAME_ACCOUNT`, 404 `ACCOUNT_NOT_FOUND`/`NOT_FOUND`, 409 `INSUFFICIENT_FUNDS`, 422 `IDEMPOTENCY_KEY_REUSED`.

## How correctness is guaranteed

- **Integer paise only.** Amounts are 1 to 1,000,000,000; floats, strings and booleans are rejected.
- **No overdraft, even under races.** `BEGIN IMMEDIATE` takes the write lock, and `UPDATE … WHERE balance >= amount` checks and debits in one statement. `CHECK (balance >= 0)` backs it up.
- **All or nothing.** The balance change, its ledger row and the stored idempotency response commit in one transaction.
- **Idempotency.** A replayed key returns the stored response, including a refusal, so a retry after a top-up can't move money. The same key with a different body returns 422.

## How I checked my work

- **Service tests:** success, refusal (both balances unchanged), exact balance, validation, idempotency, reopening the database.
- **Concurrency tests:** 2,000 random transfers from 20 threads reconcile with the ledger and conserve the total; ten racing 30-paise debits on 100 paise give exactly 3 successes; ten threads retrying one key make one transfer.
- **HTTP tests:** a real server on an ephemeral port, covering the full flow, bad bodies and replays.
- **Mutation checks:** removing the overdraft guard, replacing the atomic debit with read-then-write, or dropping `BEGIN IMMEDIATE` each makes the tests fail.

## What I'd change

Move to Postgres with a double-entry ledger: each transfer appends a debit and a credit, and balances are derived from or reconciled against them. Lock accounts with `SELECT … FOR UPDATE` in ascending ID order to avoid deadlocks.

**Known limits:** loopback only, no auth; idempotency keys are global and never expire; one currency; SQLite allows one writer at a time; no pagination.

## How I used Codex

I wrote a detailed spec first: stdlib only, SQLite, integer paise, an atomic conditional debit, idempotency stored in the same transaction, and the exact tests I wanted. Codex proposed a short plan that followed it and built it; its only addition was `tests/__init__.py` so discovery works on Python 3.10. I then checked the result myself with the mutation checks and bad-input probes above, which led to trimming this README and clarifying why `run_movement` returns a refusal instead of raising it.

**Time spent:** about 30 minutes, finished.
