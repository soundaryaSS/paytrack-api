import hashlib
import hmac
import json
from pathlib import Path

from app.config import settings
from app.database import SessionLocal
from app.worker import process_next_job


def signup_and_login(client, email: str, password: str = "password123"):
    signup_res = client.post("/auth/signup", json={"email": email, "password": password})
    assert signup_res.status_code == 201
    user = signup_res.json()

    login_res = client.post("/auth/login", json={"email": email, "password": password})
    assert login_res.status_code == 200
    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    return user, headers


def test_health(client):
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


def test_auth_signup_conflict_login_and_me(client):
    user, headers = signup_and_login(client, "alice@test.com")
    assert "password_hash" not in user

    # Duplicate email -> 409 Conflict
    dup = client.post("/auth/signup", json={"email": "alice@test.com", "password": "password123"})
    assert dup.status_code == 409

    # Wrong password -> 401
    bad_login = client.post("/auth/login", json={"email": "alice@test.com", "password": "wrongpass"})
    assert bad_login.status_code == 401

    # Protected route without token -> 401; with token -> 200
    assert client.get("/auth/me").status_code == 401
    me = client.get("/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["email"] == "alice@test.com"


def test_deposit_idempotent_transfer_and_insufficient_balance(client):
    _, u1_headers = signup_and_login(client, "u1@test.com")
    u2, _ = signup_and_login(client, "u2@test.com")

    assert client.post("/wallets/deposit", json={"amount": "1000.00"}, headers=u1_headers).status_code == 201

    # First transfer with Idempotency-Key
    tx_headers = {**u1_headers, "Idempotency-Key": "key-1"}
    res1 = client.post(
        "/wallets/transfer",
        json={"to_user_id": u2["id"], "amount": "250.00", "category": "food"},
        headers=tx_headers,
    )
    assert res1.status_code == 201

    # Replay exact same Idempotency-Key -> MUST NOT charge twice!
    res2 = client.post(
        "/wallets/transfer",
        json={"to_user_id": u2["id"], "amount": "250.00", "category": "food"},
        headers=tx_headers,
    )
    assert res2.status_code == 201
    assert res2.json() == res1.json()
    assert client.get("/wallets/me", headers=u1_headers).json()["balance"] == "750.00"

    # Insufficient balance -> 400
    over = client.post(
        "/wallets/transfer",
        json={"to_user_id": u2["id"], "amount": "9000.00", "category": "bills"},
        headers={**u1_headers, "Idempotency-Key": "key-2"},
    )
    assert over.status_code == 400


def test_cursor_pagination_and_redis_cache(client):
    _, u1_headers = signup_and_login(client, "rep1@test.com")
    u2, _ = signup_and_login(client, "rep2@test.com")

    client.post("/wallets/deposit", json={"amount": "1000.00"}, headers=u1_headers)
    client.post(
        "/wallets/transfer",
        json={"to_user_id": u2["id"], "amount": "100.00", "category": "food"},
        headers={**u1_headers, "Idempotency-Key": "r-1"},
    )
    client.post(
        "/wallets/transfer",
        json={"to_user_id": u2["id"], "amount": "300.00", "category": "bills"},
        headers={**u1_headers, "Idempotency-Key": "r-2"},
    )

    # Cursor pagination: 3 transactions total -> page 1 (2 items), page 2 (1 item)
    p1 = client.get("/reports/transactions?limit=2", headers=u1_headers).json()
    assert len(p1["items"]) == 2
    assert p1["next_cursor"] is not None

    p2 = client.get(f"/reports/transactions?limit=2&after_id={p1['next_cursor']}", headers=u1_headers).json()
    assert len(p2["items"]) == 1

    # Redis Cache Miss -> Cache Hit
    m1 = client.get("/reports/monthly", headers=u1_headers).json()
    assert m1["cache"] == "miss"
    assert m1["top_categories"][0]["category"] == "bills"
    assert m1["top_categories"][0]["rank"] == 1

    m2 = client.get("/reports/monthly", headers=u1_headers).json()
    assert m2["cache"] == "hit"


def test_async_export_worker_and_webhook_signature(client):
    _, headers = signup_and_login(client, "exp@test.com")
    client.post("/wallets/deposit", json={"amount": "500.00"}, headers=headers)

    job_res = client.post("/exports", json={"callback_url": None}, headers=headers)
    assert job_res.status_code == 202
    job_id = job_res.json()["id"]

    with SessionLocal() as db:
        assert process_next_job(db) is True

    status_res = client.get(f"/exports/{job_id}", headers=headers)
    assert status_res.status_code == 200
    body = status_res.json()
    assert body["status"] == "COMPLETED"
    assert body["row_count"] == 1
    assert Path(body["file_path"]).exists()

    # Verify HMAC webhook signature check
    payload = json.dumps({"job_id": job_id, "status": "COMPLETED"}).encode("utf-8")
    valid_sig = hmac.new(settings.webhook_secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()

    assert client.post("/exports/webhook-test", content=payload, headers={"X-PayTrack-Signature": "bad"}).status_code == 401
    assert client.post("/exports/webhook-test", content=payload, headers={"X-PayTrack-Signature": valid_sig}).status_code == 200


def test_login_rate_limiting(client):
    client.post("/auth/signup", json={"email": "rl@test.com", "password": "password123"})

    for _ in range(5):
        res = client.post("/auth/login", json={"email": "rl@test.com", "password": "wrongpass"})
        assert res.status_code == 401

    # 6th request within 60s -> blocked with 429 + Retry-After!
    blocked = client.post("/auth/login", json={"email": "rl@test.com", "password": "wrong"})
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers