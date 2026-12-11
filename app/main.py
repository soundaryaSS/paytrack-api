from fastapi import FastAPI

app = FastAPI(
    title="PayTrack API",
    version="0.1.0",
    description="Idempotent Wallet & Expense API",
)


@app.get("/health", tags=["Health"])
def health_check():
    return {"status": "ok"}