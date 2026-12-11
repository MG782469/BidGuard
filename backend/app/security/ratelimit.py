"""Sliding-window rate limits per client and route group. Redis-backed when available so replicas share counts."""

import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

from app.config import settings

LIMITS = {"auth": (10, 60), "upload": (30, 60), "copilot": (20, 60), "default": (300, 60)}

_lock = threading.Lock()
_hits: dict[str, deque[float]] = defaultdict(deque)
_redis = None


def _redis_client():
    global _redis
    if _redis is None and settings.redis_url:
        import redis
        _redis = redis.Redis.from_url(settings.redis_url)
    return _redis


def _client_key(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return forwarded.split(",")[0].strip() if forwarded else (request.client.host if request.client else "unknown")


def check(request: Request, group: str) -> None:
    if not settings.rate_limit_enabled:
        return
    limit, window = LIMITS[group]
    key = f"rl:{group}:{_client_key(request)}"
    now = time.time()
    client = _redis_client()
    if client is not None:
        try:
            pipe = client.pipeline()
            pipe.zremrangebyscore(key, 0, now - window)
            pipe.zadd(key, {f"{now}": now})
            pipe.zcard(key)
            pipe.expire(key, window)
            count = pipe.execute()[2]
        except Exception:  # Redis down: fall back to the local window rather than failing requests
            count = _local(key, now, window)
    else:
        count = _local(key, now, window)
    if count > limit:
        raise HTTPException(429, "Too many requests. Please slow down.", headers={"Retry-After": str(window)})


def _local(key: str, now: float, window: int) -> int:
    with _lock:
        q = _hits[key]
        while q and q[0] < now - window:
            q.popleft()
        q.append(now)
        return len(q)


def limiter(group: str):
    def dependency(request: Request) -> None:
        check(request, group)
    return dependency


def reset() -> None:
    with _lock:
        _hits.clear()
