from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import get_current_tenant
from app.models import Tenant, UsageEvent

router = APIRouter()


@router.get("/reports/usage")
def usage_report(
    tenant: Tenant = Depends(get_current_tenant),
    db: Session = Depends(get_db),
):
    """Aggregates this tenant's usage events into a per-endpoint,
    per-day summary — the shape a billing system would consume."""
    rows = (
        db.query(
            func.date(UsageEvent.timestamp).label("date"),
            UsageEvent.endpoint,
            func.count(UsageEvent.id).label("call_count"),
        )
        .filter(UsageEvent.tenant_id == tenant.id)
        .group_by(func.date(UsageEvent.timestamp), UsageEvent.endpoint)
        .order_by(func.date(UsageEvent.timestamp).desc())
        .all()
    )

    return [
        {"date": str(row.date), "endpoint": row.endpoint, "call_count": row.call_count}
        for row in rows
    ]