from app.rate_limit import rate_limit
from app.cache import redis_client
from fastapi import APIRouter, Depends, Header, HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import IdempotencyKey, Transaction, User, Wallet
from app.routers.auth import get_current_user
from app.schemas import DepositIn, TransactionOut, TransferIn, WalletOut

router = APIRouter(prefix="/wallets", tags=["Wallets"])


@router.get("/me", response_model=WalletOut)
def get_my_wallet(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    wallet = db.scalar(select(Wallet).where(Wallet.user_id == current_user.id))
    if not wallet:
        raise HTTPException(status_code=404, detail="Wallet not found")
    return wallet


@router.post("/deposit", response_model=TransactionOut, status_code=status.HTTP_201_CREATED)
def deposit_money(
    payload: DepositIn,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    wallet = db.scalar(
        select(Wallet).where(Wallet.user_id == current_user.id).with_for_update()
    )
    wallet.balance += payload.amount

    tx = Transaction(
        from_wallet_id=None,
        to_wallet_id=wallet.id,
        amount=payload.amount,
        category="deposit",
    )
    db.add(tx)
    db.commit()
    db.refresh(tx)
    return tx


@router.post(
    "/transfer",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("transfer", max_requests=10, window_seconds=60))],
)
def transfer_money(
    payload: TransferIn,
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=1, max_length=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if payload.to_user_id == current_user.id:
        raise HTTPException(status_code=400, detail="Cannot transfer to yourself")

    # 1. Check if this Idempotency-Key already completed earlier!
    existing_key = db.scalar(
        select(IdempotencyKey).where(
            IdempotencyKey.key == idempotency_key,
            IdempotencyKey.user_id == current_user.id,
        )
    )
    if existing_key:
        return JSONResponse(
            status_code=existing_key.response_status,
            content=existing_key.response_body,
        )

    # 2. Look up sender & receiver wallets
    sender_wallet = db.scalar(select(Wallet).where(Wallet.user_id == current_user.id))
    receiver_wallet = db.scalar(select(Wallet).where(Wallet.user_id == payload.to_user_id))
    if not sender_wallet or not receiver_wallet:
        raise HTTPException(status_code=404, detail="Recipient wallet not found")

    # 3. Lock BOTH wallets sorted by Wallet.id -> prevents deadlocks!
    locked_wallets = db.scalars(
        select(Wallet)
        .where(Wallet.id.in_([sender_wallet.id, receiver_wallet.id]))
        .order_by(Wallet.id)
        .with_for_update()
    ).all()
    wallet_map = {w.id: w for w in locked_wallets}
    from_w = wallet_map[sender_wallet.id]
    to_w = wallet_map[receiver_wallet.id]

    # 4. Check balance AFTER locking rows!
    if from_w.balance < payload.amount:
        raise HTTPException(status_code=400, detail="Insufficient balance")

    # 5. Atomic debit + credit + ledger row + idempotency key in 1 transaction
    from_w.balance -= payload.amount
    to_w.balance += payload.amount

    tx = Transaction(
        from_wallet_id=from_w.id,
        to_wallet_id=to_w.id,
        amount=payload.amount,
        category=payload.category,
    )
    db.add(tx)
    db.flush()

    response_data = TransactionOut.model_validate(tx).model_dump(mode="json")

    db.add(
        IdempotencyKey(
            key=idempotency_key,
            user_id=current_user.id,
            response_status=status.HTTP_201_CREATED,
            response_body=response_data,
        )
    )
    db.commit()
    redis_client.delete(f"report:monthly:{current_user.id}")
    return JSONResponse(status_code=status.HTTP_201_CREATED, content=response_data)