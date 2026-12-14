"""
Per-email and per-IP brute-force protection for login endpoints.

Primary store: Redis  (same TTL sliding window as the main rate limiter).
Fallback store: in-process dict, used when Redis is unavailable.

Counters track only *failed* login attempts.  A successful login resets the
email counter.  IP counters are independent and are never reset on success.
"""
import asyncio
import logging
import time
from typing import Dict, Tuple

from app.config import settings

logger = logging.getLogger("nomad.login_limiter")

# ---------------------------------------------------------------------------
# In-memory fallback (used when Redis is offline)
# ---------------------------------------------------------------------------

# {key: (count, window_start_time)}
_mem_store: Dict[str, Tuple[int, float]] = {}
_mem_lock = asyncio.Lock()


async def _mem_incr(key: str, window_seconds: int) -> Tuple[int, int]:
    """Increment an in-memory counter, returning (count, ttl_remaining)."""
    async with _mem_lock:
        now = time.time()
        count, window_start = _mem_store.get(key, (0, now))
        if now - window_start >= window_seconds:
            # Window expired — start a fresh one
            count = 0
            window_start = now
        count += 1
        _mem_store[key] = (count, window_start)
        ttl = max(0, int(window_seconds - (now - window_start)))
        return count, ttl


async def _mem_delete(key: str) -> None:
    """Remove an in-memory counter."""
    async with _mem_lock:
        _mem_store.pop(key, None)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def record_login_failure(email: str, ip: str) -> Tuple[bool, int]:
    """
    Record a failed login attempt for *email* (and independently for *ip*).

    Returns (blocked, retry_after_seconds).
      - blocked=True when either the email or IP counter exceeds the configured limit.
      - retry_after_seconds is 0 when blocked=False.
    """
    limit = settings.LOGIN_RATE_LIMIT_ATTEMPTS
    window = settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS

    email_key = f"login_fail:email:{email.lower()}"
    count, ttl = await _redis_incr_or_fallback(email_key, window)

    ip_blocked = False
    ip_ttl = 0
    if ip and ip != "unknown":
        ip_key = f"login_fail:ip:{ip}"
        ip_count, ip_ttl = await _redis_incr_or_fallback(ip_key, window)
        if ip_count > limit:
            ip_blocked = True

    if ip_blocked:
        return True, max(1, ip_ttl)

    if count > limit:
        return True, max(1, ttl)

    return False, 0


async def reset_login_counter(email: str) -> None:
    """Reset the failure counter for *email* after a successful login."""
    email_key = f"login_fail:email:{email.lower()}"
    await _redis_delete_or_fallback(email_key)


async def clear_in_memory_store() -> None:
    """Clear in-memory fallback counters (useful in tests)."""
    async with _mem_lock:
        _mem_store.clear()


async def _redis_incr_or_fallback(key: str, window: int) -> Tuple[int, int]:
    """Try Redis first; fall back to in-memory on error.

    Fixed window, matching the main rate limiter: TTL is set only when this
    call created the key (count == 1), never refreshed on later attempts.
    Refreshing it on every attempt would let a sustained attacker (or a user
    who keeps mistyping their password) push the window forward forever,
    so the lockout would never expire as long as attempts kept coming in.
    """
    from app.core.redis import get_redis_client, is_redis_offline, record_redis_failure

    if not is_redis_offline():
        try:
            client = get_redis_client()
            count = await client.incr(key)
            if count == 1:
                await client.expire(key, window)
                ttl = window
            else:
                ttl = await client.ttl(key)
                if ttl is None or ttl < 0:
                    # Lost its TTL somehow (e.g. race on key creation) — repair it.
                    await client.expire(key, window)
                    ttl = window
            return int(count), int(ttl)
        except Exception as exc:
            record_redis_failure()
            logger.warning("Redis login limiter fallback to memory: %s", exc)

    # In-memory fallback
    return await _mem_incr(key, window)


async def _redis_delete_or_fallback(key: str) -> None:
    """Try to delete key in Redis; fall back to in-memory on error."""
    from app.core.redis import get_redis_client, is_redis_offline, record_redis_failure

    if not is_redis_offline():
        try:
            client = get_redis_client()
            await client.delete(key)
            return
        except Exception as exc:
            record_redis_failure()
            logger.warning("Redis login limiter delete fallback to memory: %s", exc)

    await _mem_delete(key)


REGISTRATION_LIMIT_ATTEMPTS: int = 10
REGISTRATION_LIMIT_WINDOW_SECONDS: int = settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS


async def record_registration_attempt(ip: str) -> Tuple[bool, int]:
    """Record one registration attempt for *ip*.

    Returns (blocked, retry_after_seconds). blocked=True once the IP has
    exceeded REGISTRATION_LIMIT_ATTEMPTS within the rolling window.
    """
    if not ip or ip == "unknown":
        return False, 0

    key = f"register_attempt:ip:{ip}"
    count, ttl = await _redis_incr_or_fallback(key, REGISTRATION_LIMIT_WINDOW_SECONDS)

    if count > REGISTRATION_LIMIT_ATTEMPTS:
        return True, max(1, ttl)
    return False, 0

