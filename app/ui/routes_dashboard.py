from typing import Optional
import asyncio
from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, Permission, get_db, get_optional_auth
from app.api.routes_auth import _client_ip
from app.config import settings
from app.core.errors import NotFoundError, ValidationFailed
from app.core.login_limiter import record_login_failure, reset_login_counter
from app.core.security import create_access_token, verify_password
from app.models.api_key import ApiKeyScope
from app.models.tenant import Tenant, User
from app.schemas.auth import KeyCreate
from app.schemas.resource import Page, PaginationParams, ProjectResponse
from app.services import keys as key_service
from app.services import projects as project_service
from app.services import reports as report_service
from app.services import users as user_service
from app.ui import require_htmx, templates, ui_context, ui_require


router = APIRouter(prefix="/ui", tags=["UI Portal"], include_in_schema=False)


@router.get("/login", response_class=HTMLResponse)
async def login_page(
    request: Request,
    auth: AuthContext | None = Depends(get_optional_auth),
):
    """Render browser login page. Redirect to dashboard if already authenticated."""
    if auth:
        return RedirectResponse(url="/ui/dashboard", status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(request, "login.html", {"error": None})


@router.post("/login", response_class=HTMLResponse)
async def handle_login(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    db: AsyncSession = Depends(get_db),
):
    """Handle form submission login, set secure HTTP-only cookie, and redirect."""
    email_lower = email.lower().strip()
    stmt = select(User).where(User.email == email_lower).where(User.is_active.is_(True))
    res = await db.execute(stmt)
    user = res.scalar_one_or_none()

    password_ok = False
    if user:
        password_ok = await asyncio.to_thread(verify_password, password, user.hashed_password)

    if not user or not password_ok:
        blocked, retry_after = await record_login_failure(email_lower, _client_ip(request))
        if blocked:
            return templates.TemplateResponse(
                request,
                "login.html",
                {
                    "error": (
                        f"Too many failed login attempts. "
                        f"Try again in {retry_after} seconds."
                    )
                },
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                headers={"Retry-After": str(retry_after)},
            )
        return templates.TemplateResponse(
            request,
            "login.html",
            {"error": "Invalid email or password"},
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    tenant = await db.get(Tenant, user.tenant_id)
    if not tenant or not tenant.is_active:
        return templates.TemplateResponse(
            request,
            "login.html",
            {"error": "Tenant organization has been deactivated"},
            status_code=status.HTTP_403_FORBIDDEN,
        )

    # Successful login — reset failure counter and issue cookie
    await reset_login_counter(email_lower)

    # Issue JWT Token
    token = create_access_token(
        data={"sub": user.id, "tenant_id": tenant.id, "role": user.role.value, "email": user.email}
    )

    response = RedirectResponse(url="/ui/dashboard", status_code=status.HTTP_303_SEE_OTHER)
    response.set_cookie(
        key="access_token",
        value=f"Bearer {token}",
        httponly=True,
        samesite="lax",
        secure=not settings.DEBUG,
        max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )
    return response


@router.get("/logout")
async def logout():
    """Clear session cookie and redirect to login."""
    response = RedirectResponse(url="/ui/login", status_code=status.HTTP_303_SEE_OTHER)
    response.delete_cookie(key="access_token")
    return response


@router.get("/dashboard", response_class=HTMLResponse)
async def dashboard(
    request: Request,
    ctx: AuthContext = Depends(ui_context),
    db: AsyncSession = Depends(get_db),
):
    """Main unified SaaS developer portal dashboard."""
    # 1. Fetch real-time quota
    quota = await report_service.get_quota_status(ctx.tenant_id, ctx.tenant.tier)

    # 2. Fetch API keys (dashboard shows the most recent 100; full pagination
    # is available via the paginated GET /keys API endpoint)
    api_keys, _ = await key_service.list_keys(db, ctx.tenant_id, PaginationParams(page=1, limit=100))

    # 3. Fetch initial projects page
    params = PaginationParams(page=1, limit=10)
    items, total = await project_service.list_projects(db, ctx.tenant_id, params)
    project_responses = [ProjectResponse.model_validate(p) for p in items]
    project_page = Page.build(project_responses, total, params)

    # 4. Resolve actor names for project rows
    actor_names = await project_service.resolve_project_names(db, ctx.tenant_id, project_responses)

    # 5. Fetch team members
    members = await user_service.list_members(db, ctx.tenant_id)

    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "ctx": ctx,
            "tenant": ctx.tenant,
            "user": ctx.user,
            "quota": quota,
            "api_keys": api_keys,
            "members": members,
            "projects_page": project_page,
            "actor_names": actor_names,
            "can_delete": ctx.has(Permission.DELETE),
            "can_write": ctx.has(Permission.WRITE),
            "is_owner": ctx.role == "owner",
        },
    )


@router.post("/keys", response_class=HTMLResponse, dependencies=[Depends(require_htmx)])
async def create_key_htmx(
    request: Request,
    name: str = Form(...),
    scope: str = Form("read"),
    expires_days: Optional[int] = Form(None),
    ctx: AuthContext = Depends(ui_require(Permission.WRITE)),
    db: AsyncSession = Depends(get_db),
):
    """HTMX endpoint: create key and return a <tr> fragment with raw key modal/alert."""
    try:
        scope_enum = ApiKeyScope(scope.lower())
    except ValueError:
        scope_enum = ApiKeyScope.READ

    try:
        payload = KeyCreate(name=name, scope=scope_enum, expires_days=expires_days)
    except ValidationError:
        raise ValidationFailed("Key name must be 2 to 100 characters") from None

    api_key, raw_key = await key_service.create_key(db, ctx, payload)
    return templates.TemplateResponse(
        request,
        "components/key_row.html",
        {
            "key": api_key,
            "raw_key": raw_key,
            "can_delete": ctx.has(Permission.DELETE),
        },
    )


@router.delete("/keys/{key_id}", dependencies=[Depends(require_htmx)])
async def revoke_key_htmx(
    key_id: str,
    ctx: AuthContext = Depends(ui_require(Permission.DELETE)),
    db: AsyncSession = Depends(get_db),
):
    """HTMX endpoint: deactivate key and return empty 200 for HTMX row swap."""
    try:
        await key_service.revoke_key(db, ctx, key_id)
        return Response(status_code=200)
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Key not found")

