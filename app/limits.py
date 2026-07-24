import time
import redis

from app.config import (
    REDIS_URL,
    RATE_LIMIT_FREE_PER_MIN,
    RATE_LIMIT_PRO_PER_MIN,
    QUOTA_FREE_PER_MONTH,
    QUOTA_PRO_PER_MONTH,
)

redis_client = redis.Redis.from_url(REDIS_URL, decode_responses=True)

# Atomic "increment and check limit" — runs as a single operation inside Redis,
# so concurrent requests can never both read the same pre-increment value.
# KEYS[1] = the counter key
# ARGV[1] = limit
# ARGV[2] = TTL in seconds (window size)
RATE_LIMIT_LUA = """
local current = redis.call("INCR", KEYS[1])
if current == 1 then
    redis.call("EXPIRE", KEYS[1], ARGV[2])
end
if current > tonumber(ARGV[1]) then
    return 0
else
    return 1
end
"""

_rate_limit_script = redis_client.register_script(RATE_LIMIT_LUA)


def check_rate_limit(tenant_id: str, tier: str) -> bool:
    """Returns True if the request is allowed, False if rate-limited."""
    limit = RATE_LIMIT_PRO_PER_MIN if tier == "pro" else RATE_LIMIT_FREE_PER_MIN
    key = f"ratelimit:{tenant_id}:{int(time.time() // 60)}"  # new window every 60s
    allowed = _rate_limit_script(keys=[key], args=[limit, 60])
    return allowed == 1


def check_quota(tenant_id: str, tier: str) -> bool:
    """Returns True if under monthly quota, False if exceeded."""
    limit = QUOTA_PRO_PER_MONTH if tier == "pro" else QUOTA_FREE_PER_MONTH
    month_key = time.strftime("%Y-%m")
    key = f"quota:{tenant_id}:{month_key}"
    allowed = _rate_limit_script(keys=[key], args=[limit, 60 * 60 * 24 * 31])
    return allowed == 1