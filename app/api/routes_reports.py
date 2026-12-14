"""REST API endpoints for telemetry and usage metrics reporting."""
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, Permission, get_db, require_permission
from app.schemas.resource import QuotaStatus, UsageReport
from app.services import reports as report_service

router = APIRouter(prefix="/reports", tags=["Reports & Metering"])


@router.get(
    "/usage",
    response_model=UsageReport,
    summary="Get tenant API usage report",
)
async def get_usage_report(
    ctx: AuthContext = Depends(require_permission(Permission.READ)),
    db: AsyncSession = Depends(get_db),
):
    """Aggregate all historical API calls, error rates, and latencies for the tenant."""
    return await report_service.get_usage_report(db, ctx.tenant_id)


@router.get(
    "/quota",
    response_model=QuotaStatus,
    summary="Get real-time tenant quota consumption",
)
async def get_quota_status(
    ctx: AuthContext = Depends(require_permission(Permission.READ)),
):
    """Query current calendar month quota usage and limits from Redis."""
    return await report_service.get_quota_status(ctx.tenant_id, ctx.tenant.tier)
