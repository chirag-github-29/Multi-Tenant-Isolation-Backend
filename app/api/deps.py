"""FastAPI dependency injection: dual-auth (JWT / API Key), tenant context, and rate limiting."""
import enum
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, List, Optional
from fastapi import Depends, Header, HTTPException, Request, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.errors import (
    RateLimitExceeded,
    QuotaExceeded,
    ServiceUnavailable,
)
from app.core.rate_limiter import rate_limiter
from app.core.security import decode_access_token, hash_api_key, role_str
from app.database import get_db
from app.logging_config import tenant_id_ctx
from app.models.api_key import ApiKey
from app.models.tenant import Tenant, User, UserRole

# Optional Bearer security scheme so absence doesn't auto-abort with 403
security_bearer = HTTPBearer(auto_error=False)


class Permission(str, enum.Enum):
    READ = "read"
    WRITE = "write"
    DELETE = "delete"
    ADMIN = "admin"


@dataclass
class AuthContext:
    """Carries validated tenant, identity, and authorization context for the current request."""
    tenant_id: str
    tenant: Tenant
    auth_type: str  # "jwt" or "api_key"
    user_id: Optional[str] = None
    user: Optional[User] = None
    api_key_id: Optional[str] = None
    role: Optional[str] = None
    scopes: List[str] = field(default_factory=list)

    def has(self, permission: Permission) -> bool:
        """Evaluate if the caller has the required permission."""
        # 1. JWT User Role permissions
        if self.auth_type == "jwt":
            if self.role in [UserRole.OWNER.value, UserRole.ADMIN.value]:
                return True
            if self.role == UserRole.MEMBER.value:
                # Member can read and write, but not delete or do admin actions
                return permission in [Permission.READ, Permission.WRITE]
            return permission == Permission.READ

        # 2. Machine-to-Machine API Key permissions
        if self.auth_type == "api_key":
            if "admin" in self.scopes:
                return True
            if "write" in self.scopes:
                # "write" grants read/write only; deletion and admin actions
                # require an explicitly elevated scope.
                return permission in [Permission.READ, Permission.WRITE]
            if "read" in self.scopes:
                return permission == Permission.READ

        return False


async def _authenticate(
    request: Request,
    bearer: Optional[HTTPAuthorizationCredentials],
    x_api_key: Optional[str],
    db: AsyncSession,
    enforce_limits: bool,
) -> AuthContext:
    """
    Shared authentication implementation.
    Resolves identity and tenant context, with optional API enforcement.

    Usage events are recorded AFTER the response by RequestIdMiddleware,
    using context stored in request.state (see logging_config.py).
    """
    token_str: Optional[str] = None

    # Check for session cookie fallback (for browser UI navigation)
    if not bearer and not x_api_key:
        cookie_token = request.cookies.get("access_token")
        if cookie_token:
            token_str = cookie_token.replace("Bearer ", "").strip()
    elif bearer:
        token_str = bearer.credentials

    # Case 1: Machine-to-Machine API Key Auth
    if x_api_key:
        raw_key = x_api_key.strip()
        key_hash = hash_api_key(raw_key)

        stmt = select(ApiKey).where(ApiKey.sha256_hash == key_hash)
        res = await db.execute(stmt)
        api_key_obj: Optional[ApiKey] = res.scalar_one_or_none()

        if not api_key_obj or not api_key_obj.is_active or api_key_obj.is_expired():
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid, inactive, or expired API key",
            )

        # If the key was created by a user, reject when that user is deactivated.
        if api_key_obj.user_id is not None:
            creator = await db.get(User, api_key_obj.user_id)
            if creator is None or not creator.is_active:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="API key creator account is deactivated",
                )

        # Update last_used_at in its own session so the write persists even
        # if the main request session is rolled back (e.g. on a 4xx/5xx).
        try:
            from app.database import AsyncSessionLocal
            async with AsyncSessionLocal() as _s:
                await _s.execute(
                    update(ApiKey)
                    .where(ApiKey.id == api_key_obj.id)
                    .values(last_used_at=datetime.now(timezone.utc))
                )
                await _s.commit()
        except Exception:
            pass  # telemetry failure must never break authentication

        tenant = await db.get(Tenant, api_key_obj.tenant_id)
        if not tenant or not tenant.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Associated tenant organization is inactive",
            )

        # Set tenant in logging context
        tenant_id_ctx.set(tenant.id)

        # Scopes
        scopes = [role_str(api_key_obj.scope)]

        ctx = AuthContext(
            tenant_id=tenant.id,
            tenant=tenant,
            auth_type="api_key",
            user_id=api_key_obj.user_id,
            api_key_id=api_key_obj.id,
            scopes=scopes,
        )

    # Case 2: JWT Bearer Token Auth
    elif token_str:
        try:
            payload = decode_access_token(token_str)
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired access token",
            )

        user_id = payload.get("sub")
        tenant_id = payload.get("tenant_id")

        if not user_id or not tenant_id:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Malformed token claims",
            )

        tenant = await db.get(Tenant, tenant_id)
        if not tenant or not tenant.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Tenant organization is inactive or deleted",
            )

        user = await db.get(User, user_id)
        if not user or not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User account is deactivated",
            )

        # Always read role from the live database row, never from the JWT claim.
        role = role_str(user.role)

        tenant_id_ctx.set(tenant.id)

        ctx = AuthContext(
            tenant_id=tenant.id,
            tenant=tenant,
            auth_type="jwt",
            user_id=user.id,
            user=user,
            role=role,
            scopes=["admin"] if role in [UserRole.OWNER.value, UserRole.ADMIN.value] else ["write", "read"],
        )

    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing authentication credentials (provide X-API-Key or Bearer token)",
        )

    if enforce_limits:
        # REST API traffic is rate-limited and counted for billing.
        rate_limit = settings.get_rate_limit_for_tier(ctx.tenant.tier)
        quota_limit = settings.get_quota_for_tier(ctx.tenant.tier)

        try:
            rl_res = await rate_limiter.check_rate_limit(ctx.tenant_id, rate_limit)
            request.state.rate_limit_headers = rl_res.headers
            await rate_limiter.check_quota(ctx.tenant_id, quota_limit)
        except RateLimitExceeded as exc:
            request.state.rate_limit_headers = {
                "X-RateLimit-Limit": str(rate_limit),
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(exc.retry_after),
            }
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=exc.message,
                headers={"Retry-After": str(exc.retry_after)},
            ) from exc
        except QuotaExceeded as exc:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=exc.message,
                headers={"Retry-After": "60"},
            ) from exc
        except ServiceUnavailable as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=exc.message,
            ) from exc

        request.state.usage_event_ctx = {
            "tenant_id": ctx.tenant_id,
            "actor_type": ctx.auth_type,
            "actor_id": ctx.user_id or ctx.api_key_id or "anonymous",
            "endpoint": request.url.path,
            "method": request.method,
        }

    return ctx


async def get_current_auth(
    request: Request,
    bearer: Optional[HTTPAuthorizationCredentials] = Security(security_bearer),
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
    db: AsyncSession = Depends(get_db),
) -> AuthContext:
    """
    REST API authentication dependency.

    Always enforces rate limits, monthly quota, and usage billing.
    Enforcement is intentionally not configurable through request parameters.
    """
    return await _authenticate(request, bearer, x_api_key, db, enforce_limits=True)


def require_permission(perm: Permission) -> Callable:
    """Dependency factory checking if AuthContext has required permission."""
    async def _dependency(ctx: AuthContext = Depends(get_current_auth)) -> AuthContext:
        if not ctx.has(perm):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Action requires '{perm.value}' permission",
            )
        return ctx
    return _dependency


# Helpers for UI / HTMX requests
async def get_optional_auth(
    request: Request,
    bearer: Optional[HTTPAuthorizationCredentials] = Security(security_bearer),
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
    db: AsyncSession = Depends(get_db),
) -> Optional[AuthContext]:
    """
    Soft auth dependency returning None instead of raising 401 when unauthenticated.

    Only catches 401 (bad/missing credentials).  Any other HTTPException — in
    particular 429 (rate-limited) and 503 (service unavailable) — is re-raised
    so the UI can render an appropriate page instead of silently redirecting to
    the login page.
    """
    try:
        return await _authenticate(request, bearer, x_api_key, db, enforce_limits=True)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_401_UNAUTHORIZED:
            return None
        raise
