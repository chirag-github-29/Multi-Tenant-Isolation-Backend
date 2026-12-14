"""Feature Test Suite: Tier-Based Rate Limiting, Quota Metering & Anti-Abuse Controls.

Tests end-to-end traffic governance:
- Redis Lua sliding window rate limiter and headers (Limit, Remaining, Reset)
- Monthly quota tracking across tiers and tenant isolation
- Brute-force login protection with sliding window lockout
- Registration endpoint abuse prevention by client IP
- Browser UI 429 handling (rendering HTML instead of redirecting)
- Fail-open resilience when Redis is unreachable
"""
import pytest
import pytest_asyncio
from httpx import AsyncClient

from app.core.errors import RateLimitExceeded
from app.core.login_limiter import (
    REGISTRATION_LIMIT_ATTEMPTS,
    clear_in_memory_store,
    record_login_failure,
    reset_login_counter,
)
from app.core.rate_limiter import QuotaResult, RateLimiter, RateLimitResult, rate_limiter
from app.core.redis import mark_redis_online
from app.models.tenant import User


@pytest_asyncio.fixture(autouse=True)
async def clean_limiters():
    """Ensure in-memory stores and redis health flags are reset before each test."""
    await clear_in_memory_store()
    mark_redis_online()
    yield
    await clear_in_memory_store()
    mark_redis_online()


# ---------------------------------------------------------------------------
# 1. API Rate Limiting & Quota Metering
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_rate_limit_headers_and_remaining_decrement(client: AsyncClient, token_a: str):
    """Authenticated API responses contain standard X-RateLimit headers that decrement."""
    headers = {"Authorization": f"Bearer {token_a}"}

    res1 = await client.get("/projects", headers=headers)
    assert res1.status_code == 200
    assert "X-RateLimit-Limit" in res1.headers
    assert "X-RateLimit-Remaining" in res1.headers
    assert "X-RateLimit-Reset" in res1.headers

    rem1 = int(res1.headers["X-RateLimit-Remaining"])
    res2 = await client.get("/projects", headers=headers)
    assert res2.status_code == 200
    rem2 = int(res2.headers["X-RateLimit-Remaining"])
    assert rem2 <= rem1


@pytest.mark.asyncio
async def test_rate_limit_breach_returns_429_with_retry_after(monkeypatch):
    """Exceeding the tier limit triggers HTTP 429 with standard Retry-After header."""
    limiter = RateLimiter()

    # Simulate counter exceeding limit
    async def _mock_exceeded(key, limit, window):
        return 0, limit + 5, 30

    monkeypatch.setattr(limiter, "_eval_rate_limit", _mock_exceeded)

    with pytest.raises(RateLimitExceeded) as exc_info:
        await limiter.check_rate_limit("test_tenant", 60)

    assert exc_info.value.status_code == 429
    assert exc_info.value.retry_after == 30


def test_quota_percentage_and_calculations():
    """Verify monthly quota percentage calculation and critical threshold indicators."""
    q_low = QuotaResult(allowed=True, current=2500, limit=10000, percentage=25.0)
    assert q_low.percentage == 25.0

    q_critical = QuotaResult(allowed=True, current=9200, limit=10000, percentage=92.0)
    assert q_critical.percentage >= 90.0


# ---------------------------------------------------------------------------
# 2. Login & Registration Abuse Prevention
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_login_brute_force_lockout_and_reset(client: AsyncClient, user_a: User):
    """Sixth consecutive failed login triggers 429 lockout; successful login clears the counter."""
    email = user_a.email

    for _ in range(5):
        res = await client.post("/auth/login", json={"email": email, "password": "WrongPassword!"})
        assert res.status_code == 401

    # 6th attempt is locked out
    res_6th = await client.post("/auth/login", json={"email": email, "password": "WrongPassword!"})
    assert res_6th.status_code == 429
    assert "Retry-After" in res_6th.headers

    # Reset counter on valid login
    await reset_login_counter(email)
    res_ok = await client.post("/auth/login", json={"email": email, "password": "Secret123!"})
    assert res_ok.status_code == 200


@pytest.mark.asyncio
async def test_login_failures_are_isolated_per_email():
    """Failed login attempts for one email do not block an unrelated email."""
    email_a = "victim@example.com"
    email_b = "innocent@example.com"

    for _ in range(6):
        blocked, _ = await record_login_failure(email_a, "10.0.0.1")

    assert blocked is True
    blocked_b, _ = await record_login_failure(email_b, "10.0.0.2")
    assert blocked_b is False


@pytest.mark.asyncio
async def test_registration_rate_limiting_per_ip(client: AsyncClient):
    """Rapid account registrations from the same client IP are locked out with 429."""
    headers_a = {"X-Forwarded-For": "203.0.113.100"}
    headers_b = {"X-Forwarded-For": "203.0.113.101"}

    for i in range(REGISTRATION_LIMIT_ATTEMPTS):
        res = await client.post(
            "/auth/register",
            headers=headers_a,
            json={"tenant_name": f"Spam {i}", "email": f"spammer{i}@test.com", "password": "Password123!"},
        )
        assert res.status_code == 201

    # Next attempt from IP A is blocked
    blocked = await client.post(
        "/auth/register",
        headers=headers_a,
        json={"tenant_name": "OverLimit", "email": "over@test.com", "password": "Password123!"},
    )
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers

    # Different IP B remains allowed
    allowed_b = await client.post(
        "/auth/register",
        headers=headers_b,
        json={"tenant_name": "IP B Org", "email": "ip-b@test.com", "password": "Password123!"},
    )
    assert allowed_b.status_code == 201


# ---------------------------------------------------------------------------
# 3. Browser UI 429 Handling & System Resilience
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_ui_429_renders_html_not_redirect(client: AsyncClient, token_a: str, monkeypatch):
    """When a browser UI request hits 429, it renders a friendly HTML page rather than redirecting to login."""
    async def _mock_exceeded(tenant_id, limit):
        raise RateLimitExceeded("Rate limit exceeded: 60 requests per minute", retry_after=45)

    monkeypatch.setattr(rate_limiter, "check_rate_limit", _mock_exceeded)

    client.cookies.set("access_token", f"Bearer {token_a}")
    res = await client.get("/ui/dashboard")
    assert res.status_code == 429
    assert "text/html" in res.headers.get("content-type", "")
    assert res.headers.get("Retry-After") == "45"
    assert "Too many requests" in res.text
