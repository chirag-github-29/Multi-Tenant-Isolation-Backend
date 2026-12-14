"""REST API endpoints for API Key provisioning, retrieval, and revocation."""
from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, Permission, get_db, require_permission
from app.core.security import role_str
from app.schemas.auth import KeyCreate, KeyCreatedResponse, KeyResponse
from app.schemas.resource import Page, PaginationParams
from app.services import keys as key_service

router = APIRouter(prefix="/keys", tags=["API Keys"])


@router.post(
    "",
    response_model=KeyCreatedResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create new API Key",
)
async def create_api_key(
    payload: KeyCreate,
    ctx: AuthContext = Depends(require_permission(Permission.WRITE)),
    db: AsyncSession = Depends(get_db),
):
    """Generate a new API key for M2M interactions. Returns raw key once."""
    api_key, raw_key = await key_service.create_key(db, ctx, payload)
    return KeyCreatedResponse(
        id=api_key.id,
        tenant_id=api_key.tenant_id,
        name=api_key.name,
        prefix=api_key.prefix,
        scope=role_str(api_key.scope),
        is_active=api_key.is_active,
        expires_at=api_key.expires_at,
        created_at=api_key.created_at,
        last_used_at=api_key.last_used_at,
        raw_key=raw_key,
    )


@router.get(
    "",
    response_model=Page[KeyResponse],
    summary="List tenant API Keys (paginated)",
)
async def list_api_keys(
    page: int = Query(default=1, ge=1, description="Page number"),
    limit: int = Query(default=10, ge=1, le=100, description="Items per page"),
    ctx: AuthContext = Depends(require_permission(Permission.READ)),
    db: AsyncSession = Depends(get_db),
):
    """List API keys belonging to the authenticated tenant, paginated."""
    params = PaginationParams(page=page, limit=limit)
    keys, total = await key_service.list_keys(db, ctx.tenant_id, params)
    key_responses = [
        KeyResponse(
            id=k.id,
            tenant_id=k.tenant_id,
            name=k.name,
            prefix=k.prefix,
            scope=role_str(k.scope),
            is_active=k.is_active,
            expires_at=k.expires_at,
            created_at=k.created_at,
            last_used_at=k.last_used_at,
        )
        for k in keys
    ]
    return Page.build(key_responses, total, params)


@router.delete(
    "/{key_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke API Key",
)
async def revoke_api_key(
    key_id: str,
    ctx: AuthContext = Depends(require_permission(Permission.DELETE)),
    db: AsyncSession = Depends(get_db),
):
    """Deactivate an API key immediately so it cannot make further requests."""
    await key_service.revoke_key(db, ctx, key_id)
