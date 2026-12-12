import csv
import hashlib
import hmac
import json
import time
from pathlib import Path

import httpx
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal
from app.models import ExportJob, Transaction, Wallet


def stream_wallet_transactions(db: Session, wallet_id: int, chunk_size: int = 50):
    """Generator: streams transactions in small chunks without loading all rows into RAM."""
    last_id = 0
    while True:
        batch = db.scalars(
            select(Transaction)
            .where(
                Transaction.id > last_id,
                or_(
                    Transaction.from_wallet_id == wallet_id,
                    Transaction.to_wallet_id == wallet_id,
                ),
            )
            .order_by(Transaction.id)
            .limit(chunk_size)
        ).all()

        if not batch:
            break

        yield batch
        last_id = batch[-1].id


def send_signed_webhook(callback_url: str, payload: dict) -> None:
    body_bytes = json.dumps(payload).encode("utf-8")
    signature = hmac.new(
        settings.webhook_secret.encode("utf-8"),
        body_bytes,
        hashlib.sha256,
    ).hexdigest()

    httpx.post(
        callback_url,
        content=body_bytes,
        headers={
            "Content-Type": "application/json",
            "X-PayTrack-Signature": signature,
        },
        timeout=5.0,
    )


def process_next_job(db: Session) -> bool:
    # 1. Atomically claim 1 PENDING job using FOR UPDATE SKIP LOCKED!
    job = db.scalar(
        select(ExportJob)
        .where(ExportJob.status == "PENDING")
        .order_by(ExportJob.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if not job:
        db.rollback()
        return False

    job.status = "PROCESSING"
    db.commit()

    try:
        wallet = db.scalar(select(Wallet).where(Wallet.user_id == job.user_id))
        if not wallet:
            raise ValueError("Wallet not found for user")

        export_dir = Path("exports")
        export_dir.mkdir(exist_ok=True)
        file_path = export_dir / f"export_job_{job.id}.csv"

        total_rows = 0
        with open(file_path, mode="w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["id", "from_wallet_id", "to_wallet_id", "amount", "category", "created_at"])

            for chunk in stream_wallet_transactions(db, wallet.id):
                for tx in chunk:
                    writer.writerow([
                        tx.id,
                        tx.from_wallet_id,
                        tx.to_wallet_id,
                        str(tx.amount),
                        tx.category,
                        tx.created_at.isoformat(),
                    ])
                    total_rows += 1

        job.status = "COMPLETED"
        job.file_path = str(file_path)
        job.row_count = total_rows
        db.commit()

        if job.callback_url:
            send_signed_webhook(
                job.callback_url,
                {
                    "job_id": job.id,
                    "status": job.status,
                    "row_count": job.row_count,
                    "file_path": job.file_path,
                },
            )
    except Exception as exc:
        print(f"Job {job.id} failed:", exc)
        job.status = "FAILED"
        db.commit()

    return True


def run_worker():
    print("PayTrack export worker started. Waiting for PENDING jobs...")
    while True:
        with SessionLocal() as db:
            worked = process_next_job(db)
        if not worked:
            time.sleep(2)


if __name__ == "__main__":
    run_worker()