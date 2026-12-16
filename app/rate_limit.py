from fastapi import HTTPException, Request, status

from app.cache import redis_client


def rate_limit(scope: str, max_requests: int, window_seconds: int = 60):
    def dependency(request: Request) -> None:
        forwarded = request.headers.get("X-Forwarded-For")
        client_ip = (
            forwarded.split(",")[0].strip()
            if forwarded
            else (request.client.host if request.client else "unknown")
        )
        key = f"rl:{scope}:{client_ip}"

        count = redis_client.incr(key)
        if count == 1 or redis_client.ttl(key) == -1:
            redis_client.expire(key, window_seconds)

        if count > max_requests:
            retry_after = max(redis_client.ttl(key), 1)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests. Please try again later.",
                headers={"Retry-After": str(retry_after)},
            )

    return dependency