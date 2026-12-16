# PayTrack API

![PayTrack CI](https://github.com/soundaryaSS/paytrack-api/actions/workflows/ci.yml/badge.svg)

An idempotent, production-style **Wallet, Ledger & Analytics REST API** built with **FastAPI, PostgreSQL, Redis, Alembic, and Docker**—designed around real financial backend reliability patterns.

---

## Architecture

```text
  [ Client / Swagger UI ]
            |
            |  HTTP (JSON + JWT + Idempotency-Key)
            v
  +-------------------------------------------+
  |        FastAPI Server (Uvicorn)           |
  |  - Pydantic v2 request/response schemas   |
  |  - JWT auth (bcrypt) & Redis rate limiter |
  +------------+-------------------+----------+
               |                   |
        Cache / Limits      ACID SQL + Locks
               v                   v
  +------------------+   +----------------------------+
  |      Redis       |   |       PostgreSQL 16        |
  | - Monthly report |   | - users, wallets           |
  |   cache (TTL 60s)|   | - transactions (NUMERIC)   |
  | - Fixed-window   |   | - idempotency_keys (JSONB) |
  |   rate limiting  |   | - export_jobs (queue)      |
  +------------------+   +-------------+--------------+
                                       ^
                                       | Polls: FOR UPDATE SKIP LOCKED
                         +-------------+--------------+
                         |  Background Worker (Py)    |
                         | - Streams CSV (yield)      |
                         | - Sends HMAC-SHA256 webhook|
                         +----------------------------+
```

---

## Key Engineering Decisions

* **Deadlock-Free Atomic Transfers (`SELECT ... FOR UPDATE`):** Wallet transfers lock both sender and receiver rows in ascending `wallet.id` order inside a single transaction, eliminating double-spend race conditions and deadlocks.
* **Exact Financial Precision:** All amounts use `NUMERIC(12, 2)` in PostgreSQL and Python `Decimal` with database-level `CHECK (balance >= 0)` and `CHECK (amount > 0)` constraints.
* **Idempotent Retries (`Idempotency-Key`):** Transfer responses are persisted atomically in PostgreSQL (`JSONB`) so network retries return the exact original `201` response without double-charging.
* **Fast Pagination & Analytics:** Transaction history uses keyset/cursor pagination (`WHERE id < :after_id`) backed by composite indexes `(from_wallet_id, created_at)`, while monthly analytics use PostgreSQL CTEs and window functions (`LAG()`, `DENSE_RANK()`) cached in Redis with write-time invalidation.
* **PostgreSQL-Backed Async Worker (`202 Accepted`):** Export jobs are claimed safely by workers via `SELECT ... FOR UPDATE SKIP LOCKED`, streamed in chunks using Python generators (`yield`), and delivered via HMAC-SHA256 signed webhooks (`hmac.compare_digest`).
* **Brute-Force Protection:** Redis fixed-window rate limiting (`INCR` + safe `EXPIRE`) protects `/auth/login` (5 req/min) and `/wallets/transfer` (10 req/min) with `429 Too Many Requests` and `Retry-After`.
* **Containerized & CI-Verified:** Multi-service Docker Compose (`db`, `redis`, `migrate`, `api`, `worker`) running as a non-root user, with GitHub Actions running `alembic upgrade head` and `pytest` on every PR.

---

## API Endpoints

| Method | Endpoint | Auth | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | No | Service health check |
| `POST` | `/auth/signup` | No | Register user & create wallet (`201` / `409`) |
| `POST` | `/auth/login` | No | Issue JWT token (`200` / `401` / `429`) |
| `GET` | `/auth/me` | JWT | Current authenticated user |
| `GET` | `/wallets/me` | JWT | Current wallet balance |
| `POST` | `/wallets/deposit` | JWT | Deposit funds into wallet |
| `POST` | `/wallets/transfer` | JWT + `Idempotency-Key` | Atomic wallet-to-wallet transfer (`201` / `429`) |
| `GET` | `/reports/transactions` | JWT | Cursor-paginated transaction history |
| `GET` | `/reports/monthly` | JWT | MoM spend (`LAG`) & category rank (`DENSE_RANK`) with Redis cache |
| `POST` | `/exports` | JWT | Queue async CSV export job (`202 Accepted`) |
| `GET` | `/exports/{job_id}` | JWT | Poll export job status |
| `POST` | `/exports/webhook-test` | HMAC | Verify `X-PayTrack-Signature` webhook callback |

---

## Quickstart (Docker Compose)

1. **Clone & run the full stack:**
   ```bash
   git clone https://github.com/soundaryaSS/paytrack-api.git
   cd paytrack-api
   docker compose up --build -d
   ```
   Docker automatically waits for PostgreSQL & Redis healthchecks, runs `alembic upgrade head`, and starts both the API and background worker.

2. **Open Swagger UI:**
   Visit `http://127.0.0.1:8001/docs`
   *(To test the signed webhook inside Docker, pass `"callback_url": "http://api:8000/exports/webhook-test"` in `POST /exports` and view `docker compose logs api worker`.)*

3. **Run Integration Tests (`pytest`):**
   ```bash
   python -m venv venv
   # Activate venv, copy .env.example -> .env, then:
   pip install -r requirements.txt
   pytest -v
   ```