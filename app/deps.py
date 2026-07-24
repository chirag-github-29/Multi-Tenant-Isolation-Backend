from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Tenant, UsageEvent
from app.logging_config import tenant_id_ctx
from app.limits import check_rate_limit, check_quota


def get_current_tenant(
    request: Request,
    x_api_key: str = Header(..., alias="X-API-Key"),
    db: Session = Depends(get_db),
) -> Tenant:
    tenant = db.query(Tenant).filter(Tenant.api_key == x_api_key).first()

    if tenant is None:
        raise HTTPException(status_code=401, detail="Invalid API key")

    tenant_id_ctx.set(tenant.id)

    if not check_rate_limit(tenant.id, tenant.tier):
        raise HTTPException(status_code=429, detail="Rate limit exceeded")

    if not check_quota(tenant.id, tenant.tier):
        raise HTTPException(status_code=429, detail="Monthly quota exceeded")

    # Log usage — every authenticated call gets recorded, regardless of
    # which route it hits. Status code isn't known yet at this point in
    # the request lifecycle, so we log with a placeholder and rely on the
    # request path/method for the "what happened" signal. This keeps the
    # metering pipeline dead simple: no background job needed, just a
    # row per call that /reports/usage aggregates later.
    event = UsageEvent(
        tenant_id=tenant.id,
        endpoint=f"{request.method} {request.url.path}",
        status_code=200,  # optimistic; refined below if you want status accuracy
    )
    db.add(event)
    db.commit()

    return tenant