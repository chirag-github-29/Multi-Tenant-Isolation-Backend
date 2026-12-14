"""API key generation, listing, and revocation service."""
from datetime import datetime, timedelta, timezone
from typing import List, Tuple
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext
from app.core.errors import NotFoundError, PermissionDenied
from app.core.security import generate_api_key
from app.models.api_key import ApiKey, ApiKeyScope
from app.models.audit import AuditLog
from app.models.tenant import UserRole
from app.schemas.auth import KeyCreate
from app.schemas.resource import PaginationParams
from app.services.projects import actor_type_id

# Relative privilege ranking used to prevent scope escalation when a caller
# (JWT user or API key) requests creation of a new API key.
_SCOPE_RANK = {
    ApiKeyScope.READ: 1,
    ApiKeyScope.WRITE: 2,
    ApiKeyScope.ADMIN: 3,
}


def _caller_max_scope(ctx: AuthContext) -> ApiKeyScope:
    """Determine the highest API-key scope the current caller is allowed to grant."""
    if ctx.auth_type == "jwt":
        # Owners/admins may mint keys of any scope; members are capped at "write".
        if ctx.role in (UserRole.OWNER.value, UserRole.ADMIN.value):
            return ApiKeyScope.ADMIN
        return ApiKeyScope.WRITE

    # API-key callers can never grant a scope higher than their own.
    if "admin" in ctx.scopes:
        return ApiKeyScope.ADMIN
    if "write" in ctx.scopes:
        return ApiKeyScope.WRITE
    return ApiKeyScope.READ


async def list_keys(
    db: AsyncSession,
    tenant_id: str,
    params: PaginationParams = PaginationParams(),
) -> Tuple[List[ApiKey], int]:
    """List API keys for tenant, paginated and ordered by creation date.

    Mirrors the pagination pattern used by projects/tasks (see
    app/services/projects.py::list_projects) rather than returning every
    key unpaginated, which wouldn't scale for a tenant with many keys.
    """
    count_stmt = select(func.count(ApiKey.id)).where(ApiKey.tenant_id == tenant_id)
    total = (await db.execute(count_stmt)).scalar() or 0

    stmt = (
        select(ApiKey)
        .where(ApiKey.tenant_id == tenant_id)
        .order_by(ApiKey.created_at.desc())
        .offset(params.offset)
        .limit(params.limit)
    )
    res = await db.execute(stmt)
    return list(res.scalars().all()), total


async def create_key(
    db: AsyncSession,
    ctx: AuthContext,
    payload: KeyCreate,
) -> Tuple[ApiKey, str]:
    """
    Generate and persist a new API key.
    Returns (ApiKey record, raw_key_string).
    """
    max_scope = _caller_max_scope(ctx)
    if _SCOPE_RANK[payload.scope] > _SCOPE_RANK[max_scope]:
        raise PermissionDenied(
            f"Cannot create an API key with scope '{payload.scope.value}': "
            f"caller is only permitted to grant up to '{max_scope.value}' scope"
        )

    raw_key, prefix, key_hash = generate_api_key()

    expires_at = None
    if payload.expires_days:
        expires_at = datetime.now(timezone.utc) + timedelta(days=payload.expires_days)

    api_key = ApiKey(
        tenant_id=ctx.tenant_id,
        user_id=ctx.user_id,
        name=payload.name.strip(),
        prefix=prefix,
        sha256_hash=key_hash,
        scope=payload.scope,
        is_active=True,
        expires_at=expires_at,
    )
    db.add(api_key)
    await db.flush()

    actor_type, actor_id = actor_type_id(ctx)
    audit = AuditLog(
        tenant_id=ctx.tenant_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action="api_key:create",
        resource_type="api_key",
        resource_id=api_key.id,
        details=f"Generated API key '{api_key.name}' (prefix: {api_key.prefix})",
    )
    db.add(audit)
    await db.commit()

    return api_key, raw_key


async def revoke_key(
    db: AsyncSession,
    ctx: AuthContext,
    key_id: str,
) -> bool:
    """Revoke (deactivate) an API key with tenant check."""
    stmt = (
        select(ApiKey)
        .where(ApiKey.id == key_id)
        .where(ApiKey.tenant_id == ctx.tenant_id)
    )
    res = await db.execute(stmt)
    api_key = res.scalar_one_or_none()
    if not api_key:
        raise NotFoundError("API key not found")

    api_key.is_active = False

    actor_type, actor_id = actor_type_id(ctx)
    audit = AuditLog(
        tenant_id=ctx.tenant_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action="api_key:revoke",
        resource_type="api_key",
        resource_id=api_key.id,
        details=f"Revoked API key '{api_key.name}'",
    )
    db.add(audit)
    await db.commit()
    return True
