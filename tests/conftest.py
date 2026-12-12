import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.cache import redis_client
from app.database import SessionLocal
from app.main import app


@pytest.fixture(autouse=True)
def clean_state():
    with SessionLocal() as db:
        db.execute(
            text(
                "TRUNCATE TABLE transactions, idempotency_keys, export_jobs, wallets, users RESTART IDENTITY CASCADE;"
            )
        )
        db.commit()
    redis_client.flushdb()
    yield


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c