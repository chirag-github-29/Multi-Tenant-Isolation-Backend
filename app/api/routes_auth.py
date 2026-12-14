"""REST API endpoints for authentication and tenant onboarding."""
import asyncio
from datetime import timedelta
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.login_limiter import record_login_failure, reset_login_counter, record_registration_attempt
from app.core.security import create_access_token, get_password_hash, verify_password
from app.database import get_db
from app.models.tenant import Tenant, User, UserRole
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse

router = APIRouter(prefix="/auth", tags=["Authentication"])



@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register new Tenant and Owner account",
)
async def register(request: Request, payload: RegisterRequest, db: AsyncSession = Depends(get_db)):

    blocked, retry_after = await record_registration_attempt(_client_ip(request))
    if blocked:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many registration attempts. Try again in {retry_after} seconds.",
            headers={"Retry-After": str(retry_after)},
        )

    # 1. Create Tenant
    tenant = Tenant(
        name=payload.tenant_name.strip(),
        tier="free",
        is_active=True,
    )
    db.add(tenant)
    await db.flush()

    # 2. Create Owner User — hash runs in a thread so it doesn't block the event loop
    hashed_pwd = await asyncio.to_thread(get_password_hash, payload.password)
    user = User(
        tenant_id=tenant.id,
        email=payload.email.lower().strip(),
        hashed_password=hashed_pwd,
        role=UserRole.OWNER,
        is_active=True,
    )
    db.add(user)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="An account with this email address already exists",
        ) from None
    await db.refresh(tenant)
    await db.refresh(user)

    # 3. Issue JWT Access Token
    return _issue_token(user, tenant)


def _issue_token(user: User, tenant: Tenant) -> TokenResponse:
    token = create_access_token(
        data={"sub": user.id, "tenant_id": tenant.id, "role": user.role.value, "email": user.email},
        expires_delta=timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
    )
    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user_id=user.id,
        tenant_id=tenant.id,
        tenant_name=tenant.name,
        role=user.role.value,
    )


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="User login with email and password",
)
async def login(
    request: Request,
    payload: LoginRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Authenticate user credentials and issue signed JWT access token.

    Failed attempts are counted per email (configurable limit / window).
    bcrypt verification runs in a thread pool to avoid blocking the event loop.
    """
    email_lower = payload.email.lower().strip()

    stmt = (
        select(User)
        .where(User.email == email_lower)
        .where(User.is_active.is_(True))
    )
    res = await db.execute(stmt)
    user: User | None = res.scalar_one_or_none()

    password_ok = False
    if user:
        password_ok = await asyncio.to_thread(
            verify_password, payload.password, user.hashed_password
        )

    if not user or not password_ok:
        # Record failure and check if the email should now be blocked
        blocked, retry_after = await record_login_failure(email_lower, _client_ip(request))
        if blocked:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=(
                    f"Too many failed login attempts. "
                    f"Try again in {retry_after} seconds."
                ),
                headers={"Retry-After": str(retry_after)},
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    tenant = await db.get(Tenant, user.tenant_id)
    if not tenant or not tenant.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tenant organization has been deactivated",
        )
    await reset_login_counter(email_lower)

    return _issue_token(user, tenant)


def _client_ip(request: Request) -> str:
    if settings.TRUST_PROXY_HEADERS:
        forwarded_for = request.headers.get("X-Forwarded-For")
        if forwarded_for:
            return forwarded_for.split(",")[0].strip()
    return request.client.host if request.client else "unknown"
