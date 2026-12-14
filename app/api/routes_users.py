"""REST API endpoints for tenant member management: list, invite, role updates, deactivation."""
from typing import List
from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, Permission, get_db, require_permission
from app.schemas.auth import InviteMemberRequest, UpdateRoleRequest, UserResponse
from app.services import users as user_service

router = APIRouter(prefix="/users", tags=["Team Members"])


@router.get(
    "",
    response_model=List[UserResponse],
    summary="List all tenant team members",
)
async def list_members(
    ctx: AuthContext = Depends(require_permission(Permission.READ)),
    db: AsyncSession = Depends(get_db),
):
    """Return all members belonging to the caller's tenant."""
    users = await user_service.list_members(db, ctx.tenant_id)
    return [UserResponse.model_validate(u) for u in users]


@router.post(
    "",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Invite a new member to the tenant",
)
async def invite_member(
    payload: InviteMemberRequest,
    ctx: AuthContext = Depends(require_permission(Permission.WRITE)),
    db: AsyncSession = Depends(get_db),
):
    """
    Invite a new team member with initial password and role.
    Owners can invite admins or members. Admins can only invite members.
    """
    user = await user_service.invite_member(
        db=db,
        ctx=ctx,
        email=payload.email,
        role=payload.role,
        password=payload.password,
    )
    return UserResponse.model_validate(user)


@router.patch(
    "/{user_id}/role",
    response_model=UserResponse,
    summary="Change a team member's role",
)
async def update_member_role(
    user_id: str,
    payload: UpdateRoleRequest,
    ctx: AuthContext = Depends(require_permission(Permission.WRITE)),
    db: AsyncSession = Depends(get_db),
):
    """
    Change a team member's role (admin or member).
    Only the tenant owner can change roles.
    """
    user = await user_service.change_role(
        db=db,
        ctx=ctx,
        user_id=user_id,
        new_role=payload.role,
    )
    return UserResponse.model_validate(user)


@router.delete(
    "/{user_id}",
    response_model=UserResponse,
    summary="Deactivate a team member",
)
async def deactivate_member(
    user_id: str,
    ctx: AuthContext = Depends(require_permission(Permission.DELETE)),
    db: AsyncSession = Depends(get_db),
):
    """
    Deactivate a team member so they can no longer authenticate.
    Owners can deactivate anyone except themselves. Admins can only deactivate members.
    """
    user = await user_service.deactivate_member(
        db=db,
        ctx=ctx,
        user_id=user_id,
    )
    return UserResponse.model_validate(user)


@router.post(
    "/{user_id}/reactivate",
    response_model=UserResponse,
    summary="Reactivate a team member",
)
async def reactivate_member(
    user_id: str,
    ctx: AuthContext = Depends(require_permission(Permission.WRITE)),
    db: AsyncSession = Depends(get_db),
):
    """
    Reactivate a previously deactivated team member.
    """
    user = await user_service.reactivate_member(
        db=db,
        ctx=ctx,
        user_id=user_id,
    )
    return UserResponse.model_validate(user)
