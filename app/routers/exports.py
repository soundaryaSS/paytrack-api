import hashlib
import hmac

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import ExportJob, User
from app.routers.auth import get_current_user
from app.schemas import ExportCreate, ExportJobOut

router = APIRouter(prefix="/exports", tags=["Async Exports"])


@router.post("", response_model=ExportJobOut, status_code=status.HTTP_202_ACCEPTED)
def create_export_job(
    payload: ExportCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    job = ExportJob(
        user_id=current_user.id,
        status="PENDING",
        callback_url=payload.callback_url,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


@router.get("/{job_id}", response_model=ExportJobOut)
def get_export_status(
    job_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # Check BOTH job_id AND user_id so users can't view each other's exports!
    job = db.scalar(
        select(ExportJob).where(
            ExportJob.id == job_id,
            ExportJob.user_id == current_user.id,
        )
    )
    if not job:
        raise HTTPException(status_code=404, detail="Export job not found")
    return job


@router.post("/webhook-test")
async def receive_test_webhook(
    request: Request,
    x_paytrack_signature: str = Header(default="", alias="X-PayTrack-Signature"),
):
    raw_body = await request.body()
    expected_sig = hmac.new(
        settings.webhook_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(expected_sig, x_paytrack_signature):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    print("WEBHOOK VERIFIED:", raw_body.decode("utf-8"))
    return {"verified": True}