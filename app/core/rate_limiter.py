"""Atomic Redis Lua-based rate limiting and quota tracking."""
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, Tuple

from app.config import settings
from app.core.errors import RateLimitExceeded, QuotaExceeded, ServiceUnavailable
from app.core.redis import get_redis_client, mark_redis_online, record_redis_failure

logger = logging.getLogger("nomad.rate_limiter")

# Atomic Rate Limiter Lua Script
# KEYS[1] = rate_limit key
# ARGV[1] = max limit per window
# ARGV[2] = window TTL in seconds
RATE_LIMIT_LUA = """
-- Sliding window limiter. Store request timestamps in a sorted set.
-- KEYS[1] = rate limit key
-- ARGV[1] = max requests
-- ARGV[2] = window seconds
local now = redis.call("TIME")
local current = tonumber(now[1]) * 1000 + math.floor(tonumber(now[2]) / 1000)
local window_start = current - (tonumber(ARGV[2]) * 1000)

redis.call("ZREMRANGEBYSCORE", KEYS[1], 0, window_start)
local count = redis.call("ZCARD", KEYS[1])

redis.call("EXPIRE", KEYS[1], ARGV[2])
local ttl = redis.call("TTL", KEYS[1])

-- Check BEFORE adding: if already at or above the limit, block immediately.
if count >= tonumber(ARGV[1]) then
    return {0, count, ttl}
end

-- Under the limit — record this request and allow it.
redis.call("ZADD", KEYS[1], current, tostring(current) .. "-" .. tostring(count))
count = count + 1
return {1, count, ttl}
"""


# Atomic Monthly Quota Lua Script
# KEYS[1] = quota key (e.g., quota:{tenant_id}:{YYYY-MM})
# ARGV[1] = monthly quota limit
# ARGV[2] = TTL in seconds (~35 days)
QUOTA_LUA = """
local current = redis.call("INCR", KEYS[1])
if current == 1 then
    redis.call("EXPIRE", KEYS[1], ARGV[2])
end
if current > tonumber(ARGV[1]) then
    return {0, current}
else
    return {1, current}
end
"""


@dataclass
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    reset_seconds: int

    @property
    def headers(self) -> Dict[str, str]:
        return {
            "X-RateLimit-Limit": str(self.limit),
            "X-RateLimit-Remaining": str(max(0, self.remaining)),
            "X-RateLimit-Reset": str(self.reset_seconds),
        }


@dataclass
class QuotaResult:
    allowed: bool
    current: int
    limit: int
    percentage: float


class RateLimiter:
    """Enterprise rate limiter utilizing atomic Redis Lua scripts."""

    def __init__(self) -> None:
        self._rate_limit_sha: str | None = None
        self._quota_sha: str | None = None

    async def _eval_rate_limit(
        self, key: str, limit: int, window: int
    ) -> Tuple[int, int, int]:
        from app.core.redis import is_redis_offline
        if is_redis_offline():
            if settings.REDIS_FAIL_MODE == "closed":
                raise ServiceUnavailable("Rate limiter unavailable")
            return 1, 1, window

        client = get_redis_client()
        try:
            res = await client.eval(RATE_LIMIT_LUA, 1, key, limit, window)
            mark_redis_online()
            return int(res[0]), int(res[1]), int(res[2])
        except Exception as exc:
            went_offline = record_redis_failure()
            if went_offline:
                logger.critical("Redis rate limit: marking offline after consecutive failures")
            else:
                logger.warning("Redis error during rate limit check: %s", exc)
            if settings.REDIS_FAIL_MODE == "closed":
                raise ServiceUnavailable("Rate limiter unavailable") from exc
            # Fail-open: allow request with dummy TTL
            return 1, 1, window

    async def _eval_quota(self, key: str, quota: int) -> Tuple[int, int]:
        from app.core.redis import is_redis_offline
        if is_redis_offline():
            if settings.REDIS_FAIL_MODE == "closed":
                raise ServiceUnavailable("Quota tracker unavailable")
            return 1, 1

        client = get_redis_client()
        # 35 days TTL to guarantee entire month preservation
        ttl_seconds = 35 * 86400
        try:
            res = await client.eval(QUOTA_LUA, 1, key, quota, ttl_seconds)
            mark_redis_online()
            return int(res[0]), int(res[1])
        except Exception as exc:
            went_offline = record_redis_failure()
            if went_offline:
                logger.critical("Redis quota: marking offline after consecutive failures")
            else:
                logger.warning("Redis error during quota check: %s", exc)
            if settings.REDIS_FAIL_MODE == "closed":
                raise ServiceUnavailable("Quota tracker unavailable") from exc
            return 1, 1

    async def check_rate_limit(
        self, tenant_id: str, limit: int, window_seconds: int = 60
    ) -> RateLimitResult:
        """Check and increment rate limit counter atomically."""
        key = f"rate_limit:{tenant_id}"

        allowed_int, current, ttl = await self._eval_rate_limit(
            key, limit, window_seconds
        )
        remaining = max(0, limit - current)
        result = RateLimitResult(
            allowed=(allowed_int == 1),
            limit=limit,
            remaining=remaining,
            reset_seconds=ttl,
        )

        if not result.allowed:
            raise RateLimitExceeded(
                message=f"Rate limit exceeded: {limit} requests per minute",
                retry_after=ttl,
            )

        return result

    async def check_quota(self, tenant_id: str, monthly_limit: int) -> QuotaResult:
        """Check and increment calendar month quota counter."""
        now = datetime.now(timezone.utc)
        month_str = now.strftime("%Y-%m")
        key = f"quota:{tenant_id}:{month_str}"

        allowed_int, current = await self._eval_quota(key, monthly_limit)
        pct = round((current / monthly_limit) * 100, 2) if monthly_limit > 0 else 0.0

        result = QuotaResult(
            allowed=(allowed_int == 1),
            current=current,
            limit=monthly_limit,
            percentage=pct,
        )

        if not result.allowed:
            raise QuotaExceeded(
                message=f"Monthly quota exceeded: {current}/{monthly_limit} requests used this month."
            )

        return result

    async def get_current_quota_usage(
        self, tenant_id: str, monthly_limit: int
    ) -> QuotaResult:
        """Query monthly quota usage without incrementing."""
        from app.core.redis import is_redis_offline
        now = datetime.now(timezone.utc)
        month_str = now.strftime("%Y-%m")
        key = f"quota:{tenant_id}:{month_str}"

        current = 0
        if not is_redis_offline():
            client = get_redis_client()
            try:
                val = await client.get(key)
                mark_redis_online()
                current = int(val) if val else 0
            except Exception:
                record_redis_failure()
                current = 0

        pct = round((current / monthly_limit) * 100, 2) if monthly_limit > 0 else 0.0
        return QuotaResult(
            allowed=(current < monthly_limit),
            current=current,
            limit=monthly_limit,
            percentage=pct,
        )


rate_limiter = RateLimiter()
