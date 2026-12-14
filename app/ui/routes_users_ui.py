"""HTMX endpoints for interactive team member management."""
from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse
from pydantic import EmailStr, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, Permission, get_db
from app.core.errors import ValidationFailed
from app.services import users as user_service
from app.ui import require_htmx, templates, ui_require

router = APIRouter(prefix="/ui/users", tags=["UI Users"], include_in_schema=False)


@router.post("", response_class=HTMLResponse, dependencies=[Depends(require_htmx)])
async def invite_member_htmx(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    role: str = Form("member"),
    ctx: AuthContext = Depends(ui_require(Permission.WRITE)),
    db: AsyncSession = Depends(get_db),
):
    """HTMX endpoint: invite member and return <tr> fragment."""
    clean_email = email.strip()
    if not clean_email or "@" not in clean_email:
        raise ValidationFailed("A valid email address is required.")
    if len(password) < 8:
        raise ValidationFailed("Password must be at least 8 characters.")

    user = await user_service.invite_member(
        db=db,
        ctx=ctx,
        email=clean_email,
        role=role,
        password=password,
    )

    return templates.TemplateResponse(
        request,
        "components/member_row.html",
        {
            "member": user,
            "ctx": ctx,
        },
    )


@router.patch("/{user_id}/role", response_class=HTMLResponse, dependencies=[Depends(require_htmx)])
async def update_member_role_htmx(
    request: Request,
    user_id: str,
    role: str = Form(...),
    ctx: AuthContext = Depends(ui_require(Permission.WRITE)),
    db: AsyncSession = Depends(get_db),
):
    """HTMX endpoint: update user role and return updated <tr> fragment."""
    user = await user_service.change_role(
        db=db,
        ctx=ctx,
        user_id=user_id,
        new_role=role,
    )

    return templates.TemplateResponse(
        request,
        "components/member_row.html",
        {
            "member": user,
            "ctx": ctx,
        },
    )


@router.delete("/{user_id}", response_class=HTMLResponse, dependencies=[Depends(require_htmx)])
async def deactivate_member_htmx(
    request: Request,
    user_id: str,
    ctx: AuthContext = Depends(ui_require(Permission.DELETE)),
    db: AsyncSession = Depends(get_db),
):
    """HTMX endpoint: deactivate user and return updated <tr> fragment."""
    user = await user_service.deactivate_member(
        db=db,
        ctx=ctx,
        user_id=user_id,
    )

    return templates.TemplateResponse(
        request,
        "components/member_row.html",
        {
            "member": user,
            "ctx": ctx,
        },
    )


@router.post("/{user_id}/reactivate", response_class=HTMLResponse, dependencies=[Depends(require_htmx)])
async def reactivate_member_htmx(
    request: Request,
    user_id: str,
    ctx: AuthContext = Depends(ui_require(Permission.WRITE)),
    db: AsyncSession = Depends(get_db),
):
    """HTMX endpoint: reactivate user and return updated <tr> fragment."""
    user = await user_service.reactivate_member(
        db=db,
        ctx=ctx,
        user_id=user_id,
    )

    return templates.TemplateResponse(
        request,
        "components/member_row.html",
        {
            "member": user,
            "ctx": ctx,
        },
    )
