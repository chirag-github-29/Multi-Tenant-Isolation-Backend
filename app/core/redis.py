"""Redis asynchronous connection pool and client manager."""
import logging
import time
from typing import Optional
import redis.asyncio as aioredis

from app.config import settings

logger = logging.getLogger("nomad.redis")

_redis_client: Optional[aioredis.Redis] = None
_redis_offline_until: float = 0.0
# Tracks consecutive failures so a single blip does not mark Redis offline.
_redis_consecutive_failures: int = 0


def is_redis_offline() -> bool:
    """Return True if Redis was recently unreachable, skipping socket attempts."""
    return time.time() < _redis_offline_until


def mark_redis_offline(cooldown_seconds: Optional[float] = None) -> None:
    """Mark Redis as offline for cooldown period to avoid repeated socket hangs."""
    global _redis_offline_until
    secs = cooldown_seconds if cooldown_seconds is not None else settings.REDIS_OFFLINE_COOLDOWN
    _redis_offline_until = time.time() + secs


def mark_redis_online() -> None:
    """Reset offline state and consecutive failure counter when Redis responds."""
    global _redis_offline_until, _redis_consecutive_failures
    _redis_offline_until = 0.0
    _redis_consecutive_failures = 0


def record_redis_failure() -> bool:
    """
    Record one consecutive Redis failure.

    Returns True if the failure threshold has now been reached and Redis
    should be marked offline.  Logs a WARNING on each failure and CRITICAL
    when the threshold is crossed.
    """
    global _redis_consecutive_failures
    _redis_consecutive_failures += 1
    logger.warning(
        "Redis failure %d/%d",
        _redis_consecutive_failures,
        settings.REDIS_MAX_CONSECUTIVE_FAILURES,
    )
    if _redis_consecutive_failures >= settings.REDIS_MAX_CONSECUTIVE_FAILURES:
        logger.critical(
            "Redis offline after %d consecutive failures; marking offline for %ss",
            _redis_consecutive_failures,
            settings.REDIS_OFFLINE_COOLDOWN,
        )
        mark_redis_offline()
        return True
    return False


def get_redis_client() -> aioredis.Redis:
    """Return the global async Redis client instance, initializing if needed."""
    global _redis_client
    if _redis_client is None:
        _redis_client = aioredis.from_url(
            settings.REDIS_URL,
            encoding="utf-8",
            decode_responses=True,
            max_connections=20,
            socket_connect_timeout=settings.REDIS_CONNECT_TIMEOUT,
            socket_timeout=settings.REDIS_SOCKET_TIMEOUT,
        )
    return _redis_client


async def check_redis_health() -> bool:
    """Verify active Redis connectivity."""
    if is_redis_offline():
        return False
    try:
        client = get_redis_client()
        res = await client.ping()
        mark_redis_online()
        return bool(res)
    except Exception as exc:
        record_redis_failure()
        logger.warning("Redis health check failed: %s", type(exc).__name__)
        return False


async def close_redis() -> None:
    """Close Redis client connections during shutdown."""
    global _redis_client
    if _redis_client is not None:
        await _redis_client.close()
        _redis_client = None
