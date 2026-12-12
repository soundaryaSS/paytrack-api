from fastapi import FastAPI

from app.routers import auth, reports, exports, wallets
app = FastAPI(
    title="PayTrack API",
    version="0.1.0",
    description="Idempotent Wallet & Expense API",
)

app.include_router(auth.router)
app.include_router(wallets.router)
app.include_router(reports.router)
app.include_router(exports.router)

@app.get("/health", tags=["Health"])
def health_check():
    return {"status": "ok"}