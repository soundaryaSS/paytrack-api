import json

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from app.cache import redis_client
from app.database import get_db
from app.models import Transaction, User, Wallet
from app.routers.auth import get_current_user
from app.schemas import TransactionOut

router = APIRouter(prefix="/reports", tags=["Reports & Analytics"])


@router.get("/transactions")
def list_transactions_cursor(
    after_id: int | None = Query(default=None, description="Pass next_cursor from previous page"),
    limit: int = Query(default=10, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    wallet = db.scalar(select(Wallet).where(Wallet.user_id == current_user.id))
    if not wallet:
        raise HTTPException(status_code=404, detail="Wallet not found")

    stmt = select(Transaction).where(
        or_(
            Transaction.from_wallet_id == wallet.id,
            Transaction.to_wallet_id == wallet.id,
        )
    )
    if after_id is not None:
        # Cursor pagination: jumps directly via Primary Key index (unlike slow OFFSET!)
        stmt = stmt.where(Transaction.id < after_id)

    rows = db.scalars(stmt.order_by(Transaction.id.desc()).limit(limit)).all()
    items = [TransactionOut.model_validate(tx).model_dump(mode="json") for tx in rows]
    next_cursor = rows[-1].id if len(rows) == limit else None

    return {"items": items, "next_cursor": next_cursor}


@router.get("/monthly")
def monthly_analytics(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    wallet = db.scalar(select(Wallet).where(Wallet.user_id == current_user.id))
    if not wallet:
        raise HTTPException(status_code=404, detail="Wallet not found")

    cache_key = f"report:monthly:{current_user.id}"

    # 1. Cache Check (Redis)
    cached = redis_client.get(cache_key)
    if cached:
        data = json.loads(cached)   # String -> Python dict
        data["cache"] = "hit"
        return data

    # 2. Cache Miss -> PostgreSQL Window Functions (LAG + DENSE_RANK)
    monthly_sql = text("""
        WITH monthly AS (
            SELECT
                TO_CHAR(DATE_TRUNC('month', created_at), 'YYYY-MM') AS month,
                SUM(amount) AS total_spent
            FROM transactions
            WHERE from_wallet_id = :wallet_id
            GROUP BY DATE_TRUNC('month', created_at)
        )
        SELECT
            month,
            total_spent,
            COALESCE(LAG(total_spent) OVER (ORDER BY month), 0) AS prev_month_spent,
            total_spent - COALESCE(LAG(total_spent) OVER (ORDER BY month), 0) AS mom_change
        FROM monthly
        ORDER BY month;
    """)

    category_sql = text("""
        SELECT
            category,
            SUM(amount) AS total_spent,
            DENSE_RANK() OVER (ORDER BY SUM(amount) DESC) AS rank
        FROM transactions
        WHERE from_wallet_id = :wallet_id
        GROUP BY category;
    """)

    monthly_rows = db.execute(monthly_sql, {"wallet_id": wallet.id}).mappings().all()
    category_rows = db.execute(category_sql, {"wallet_id": wallet.id}).mappings().all()

    payload = {
        "monthly_trend": [
            {
                "month": r["month"],
                "total_spent": str(r["total_spent"]),
                "prev_month_spent": str(r["prev_month_spent"]),
                "mom_change": str(r["mom_change"]),
            }
            for r in monthly_rows
        ],
        "top_categories": [
            {
                "category": r["category"],
                "total_spent": str(r["total_spent"]),
                "rank": r["rank"],
            }
            for r in category_rows
        ],
    }

    # 3. Save in Redis with 60-second TTL
    redis_client.set(cache_key, json.dumps(payload), ex=60)
    payload["cache"] = "miss"
    return payload