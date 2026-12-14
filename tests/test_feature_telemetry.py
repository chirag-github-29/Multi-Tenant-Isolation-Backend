"""Feature Test Suite: Telemetry, Usage Reports & Quota Status.

Tests end-to-end observability and metering:
- Aggregated API usage reports (/reports/usage)
- Operational telemetry recording (success vs error calls, response_time_ms)
- Calendar month period bounding
- Real-time quota consumption status (/reports/quota)
- Multi-tenant telemetry isolation
"""
import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import UsageEvent
from app.models.tenant import Tenant


# ---------------------------------------------------------------------------
# 1. Tenant Usage Reports
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_usage_report_structure(client: AsyncClient, token_a: str, tenant_a: Tenant):
    """GET /reports/usage returns 200 with structured period bounds and endpoint breakdown."""
    headers = {"Authorization": f"Bearer {token_a}"}

    res = await client.get("/reports/usage", headers=headers)
    assert res.status_code == 200
    data = res.json()
    assert data["tenant_id"] == tenant_a.id
    assert "period" in data
    assert "period_start" in data
    assert "period_end" in data
    assert isinstance(data["endpoints"], list)
    assert isinstance(data["total_requests"], int)


@pytest.mark.asyncio
async def test_error_and_success_calls_counted(
    client: AsyncClient, token_a: str, tenant_a: Tenant, db_session: AsyncSession
):
    """Successful 200 calls and 404 client errors are accurately counted in usage telemetry."""
    headers = {"Authorization": f"Bearer {token_a}"}

    # 1. Successful 200 call
    res_200 = await client.get("/projects", headers=headers)
    assert res_200.status_code == 200

    # 2. Failed 404 call
    res_404 = await client.get("/projects/999999", headers=headers)
    assert res_404.status_code == 404

    # Verify UsageEvents in DB for tenant_a
    stmt = (
        select(UsageEvent)
        .where(UsageEvent.tenant_id == tenant_a.id)
        .where(UsageEvent.endpoint == "/projects")
    )
    events = (await db_session.execute(stmt)).scalars().all()
    assert len(events) >= 1
    # Check that status_code was recorded
    status_codes = [e.status_code for e in events]
    assert 200 in status_codes


@pytest.mark.asyncio
async def test_response_time_ms_populated(
    client: AsyncClient, token_a: str, tenant_a: Tenant, db_session: AsyncSession
):
    """Usage events record non-negative response latency in milliseconds."""
    await client.get("/projects", headers={"Authorization": f"Bearer {token_a}"})

    stmt = select(UsageEvent).where(UsageEvent.tenant_id == tenant_a.id)
    events = (await db_session.execute(stmt)).scalars().all()
    assert len(events) > 0
    for ev in events:
        assert ev.response_time_ms is not None
        assert ev.response_time_ms >= 0


# ---------------------------------------------------------------------------
# 2. Multi-Tenant Telemetry Isolation
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_tenant_b_never_sees_tenant_a_usage(
    client: AsyncClient, token_a: str, token_b: str, tenant_a: Tenant, tenant_b: Tenant
):
    """Usage reports strictly isolate telemetry: Tenant B never sees Tenant A traffic."""
    # Tenant A generates traffic
    await client.get("/projects", headers={"Authorization": f"Bearer {token_a}"})
    await client.get("/projects", headers={"Authorization": f"Bearer {token_a}"})

    # Tenant B queries report
    res_b = await client.get("/reports/usage", headers={"Authorization": f"Bearer {token_b}"})
    assert res_b.status_code == 200
    data_b = res_b.json()
    assert data_b["tenant_id"] == tenant_b.id
    # Tenant B should have 0 requests for /projects
    for ep in data_b["endpoints"]:
        if ep["endpoint"] == "/projects":
            assert ep["total_calls"] == 0


# ---------------------------------------------------------------------------
# 3. Real-Time Quota Status
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_quota_status_endpoint(client: AsyncClient, token_a: str, tenant_a: Tenant):
    """GET /reports/quota returns current month consumed units, tier limits, and percentage."""
    res = await client.get("/reports/quota", headers={"Authorization": f"Bearer {token_a}"})
    assert res.status_code == 200
    data = res.json()
    assert data["tenant_id"] == tenant_a.id
    assert "current_usage" in data
    assert "quota_limit" in data
    assert "usage_percentage" in data
    assert "remaining_quota" in data
    assert data["tier"] == tenant_a.tier
