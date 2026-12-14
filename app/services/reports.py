"""Telemetry and usage report service."""
from datetime import datetime, timezone
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.rate_limiter import rate_limiter
from app.models.audit import UsageEvent
from app.schemas.resource import QuotaStatus, UsageReport, UsageSummaryItem


async def get_usage_report(db: AsyncSession, tenant_id: str) -> UsageReport:
    """Aggregate per-endpoint API calls and latency for the current calendar month (UTC)."""
    now = datetime.now(timezone.utc)
    # Start of the current month (inclusive)
    period_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    # Start of next month — used as exclusive upper bound
    if now.month == 12:
        period_end = period_start.replace(year=now.year + 1, month=1)
    else:
        period_end = period_start.replace(month=now.month + 1)

    stmt = (
        select(
            UsageEvent.endpoint,
            UsageEvent.method,
            func.count(UsageEvent.id).label("total_calls"),
            func.sum(
                case((UsageEvent.status_code >= 400, 1), else_=0)
            ).label("error_calls"),
            func.coalesce(func.avg(UsageEvent.response_time_ms), 0.0).label("avg_latency_ms"),
        )
        .where(UsageEvent.tenant_id == tenant_id)
        .where(UsageEvent.timestamp >= period_start)
        .where(UsageEvent.timestamp < period_end)
        .group_by(UsageEvent.endpoint, UsageEvent.method)
    )
    res = await db.execute(stmt)
    rows = res.all()

    items = [
        UsageSummaryItem(
            endpoint=row.endpoint,
            method=row.method,
            total_calls=int(row.total_calls or 0),
            error_calls=int(row.error_calls or 0),
            avg_latency_ms=round(float(row.avg_latency_ms or 0.0), 2),
        )
        for row in rows
    ]
    total_requests = sum(i.total_calls for i in items)

    return UsageReport(
        tenant_id=tenant_id,
        period=now.strftime("%Y-%m"),
        period_start=period_start.isoformat(),
        period_end=period_end.isoformat(),
        total_requests=total_requests,
        endpoints=items,
    )


async def get_quota_status(tenant_id: str, tier: str) -> QuotaStatus:
    """Fetch real-time quota consumption and rate limits from Redis."""
    monthly_limit = settings.get_quota_for_tier(tier)
    rate_limit = settings.get_rate_limit_for_tier(tier)

    quota_res = await rate_limiter.get_current_quota_usage(tenant_id, monthly_limit)
    remaining = max(0, monthly_limit - quota_res.current)

    return QuotaStatus(
        tenant_id=tenant_id,
        tier=tier,
        current_usage=quota_res.current,
        quota_limit=monthly_limit,
        usage_percentage=quota_res.percentage,
        rate_limit_per_min=rate_limit,
        remaining_quota=remaining,
    )
