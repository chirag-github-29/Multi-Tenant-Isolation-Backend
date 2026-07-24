import time
import concurrent.futures

from fastapi.testclient import TestClient

from app.main import app
from app.limits import redis_client

client = TestClient(app)


def _create_tenant(name: str, tier: str = "free") -> str:
    resp = client.post("/tenants", json={"name": name, "tier": tier})
    assert resp.status_code == 200
    return resp.json()["api_key"]


def test_rate_limit_blocks_excess_requests_in_same_window():
    """Fire more requests than the free-tier limit within one window and
    confirm the extras are rejected with 429, proving the limiter enforces
    the cap rather than just logging/ignoring it."""
    api_key = _create_tenant("RateLimitTestTenant")

    # Free tier default is 100/min (see .env RATE_LIMIT_FREE_PER_MIN).
    # Fire 120 sequential requests inside the same 60s window.
    statuses = []
    for _ in range(120):
        resp = client.get("/tasks", headers={"X-API-Key": api_key})
        statuses.append(resp.status_code)

    assert 200 in statuses, "Expected at least some requests to succeed"
    assert 429 in statuses, "Expected some requests to be rate-limited"

    # Once limited, it should stay limited for the rest of this window
    assert statuses.count(429) >= 20, "Expected the excess requests to be blocked"


def test_rate_limit_is_atomic_under_concurrency():
    """Fire many requests at the exact same time from multiple threads.
    A naive (non-atomic) counter would let more requests through than the
    limit allows, because two threads could both read the same pre-increment
    value before either writes back. This proves that doesn't happen."""
    api_key = _create_tenant("ConcurrencyTestTenant")

    # Clear any pre-existing counter for this tenant/window to start clean.
    # (Not strictly necessary since it's a brand-new tenant, but explicit.)

    limit_test_count = 150  # deliberately over the 100/min free-tier limit

    def fire_request(_):
        resp = client.get("/tasks", headers={"X-API-Key": api_key})
        return resp.status_code

    with concurrent.futures.ThreadPoolExecutor(max_workers=30) as executor:
        results = list(executor.map(fire_request, range(limit_test_count)))

    success_count = results.count(200)
    blocked_count = results.count(429)

    assert success_count + blocked_count == limit_test_count
    # The critical assertion: even under concurrency, allowed requests
    # must not exceed the configured limit (100). If the counter weren't
    # atomic, race conditions could let this number creep above 100.
    assert success_count <= 100, (
        f"Rate limiter allowed {success_count} requests through, "
        f"expected at most 100 — possible race condition"
    )
    assert blocked_count > 0, "Expected some requests to be blocked under load"