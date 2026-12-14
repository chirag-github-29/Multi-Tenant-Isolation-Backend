"""User management service: list, invite, role change, and deactivation."""
import asyncio
from typing import List, Tuple

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext
from app.core.errors import NotFoundError, ValidationFailed
from app.core.security import get_password_hash, role_str
from app.models.tenant import User, UserRole


async def list_members(
    db: AsyncSession,
    tenant_id: str,
) -> List[User]:
    """Return all users belonging to the tenant, ordered by role then email."""
    stmt = (
        select(User)
        .where(User.tenant_id == tenant_id)
        .order_by(User.role, User.email)
    )
    res = await db.execute(stmt)
    return list(res.scalars().all())


async def invite_member(
    db: AsyncSession,
    ctx: AuthContext,
    email: str,
    role: str,
    password: str,
) -> User:
    """Create a new user within the caller's tenant.

    Only owners and admins can invite. Owners can assign any role.
    Admins can only invite members (not other admins or owners).
    Raises ValidationFailed on duplicate email.
    """
    role_lower = role.lower().strip()

    # Admins cannot create admins or owners
    if ctx.role == UserRole.ADMIN.value and role_lower in ("admin", "owner"):
        raise ValidationFailed("Admins can only invite members, not other admins or owners.")

    if role_lower not in ("owner", "admin", "member"):
        raise ValidationFailed(f"Invalid role '{role}'. Must be owner, admin, or member.")

    # Check for duplicate email across all tenants (email is globally unique)
    existing = await db.execute(select(User).where(User.email == email.lower().strip()))
    if existing.scalar_one_or_none():
        raise ValidationFailed(f"A user with email '{email}' already exists.")

    hashed_pwd = await asyncio.to_thread(get_password_hash, password)
    user = User(
        tenant_id=ctx.tenant_id,
        email=email.lower().strip(),
        hashed_password=hashed_pwd,
        role=UserRole(role_lower),
        is_active=True,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def change_role(
    db: AsyncSession,
    ctx: AuthContext,
    user_id: str,
    new_role: str,
) -> User:
    """Change a user's role within the caller's tenant.

    Only owners can change roles. Cannot demote yourself (the owner).
    """
    if ctx.role != UserRole.OWNER.value:
        raise ValidationFailed("Only the tenant owner can change member roles.")

    role_lower = new_role.lower().strip()
    if role_lower not in ("admin", "member"):
        raise ValidationFailed(f"Invalid role '{new_role}'. Role must be 'admin' or 'member'.")

    # Prevent self-demotion
    if user_id == ctx.user_id:
        raise ValidationFailed("You cannot change your own role.")

    user = await _get_tenant_user(db, ctx.tenant_id, user_id, include_inactive=True)

    await db.execute(
        update(User)
        .where(User.id == user_id)
        .values(role=UserRole(role_lower))
    )
    await db.commit()
    await db.refresh(user)
    return user


async def deactivate_member(
    db: AsyncSession,
    ctx: AuthContext,
    user_id: str,
) -> User:
    """Deactivate a user so they can no longer log in.

    Cannot deactivate yourself. Admins cannot deactivate owners or admins.
    """
    if user_id == ctx.user_id:
        raise ValidationFailed("You cannot deactivate your own account.")

    if ctx.role not in (UserRole.OWNER.value, UserRole.ADMIN.value):
        raise ValidationFailed("You lack permission to deactivate users.")

    user = await _get_tenant_user(db, ctx.tenant_id, user_id, include_inactive=True)

    user_role_val = role_str(user.role)
    if user_role_val == UserRole.OWNER.value:
        raise ValidationFailed("The tenant owner account cannot be deactivated.")

    if ctx.role == UserRole.ADMIN.value and user_role_val in (UserRole.ADMIN.value, UserRole.OWNER.value):
        raise ValidationFailed("Admins cannot deactivate other admins or owners.")

    await db.execute(
        update(User)
        .where(User.id == user_id)
        .values(is_active=False)
    )
    await db.commit()
    await db.refresh(user)
    return user


async def reactivate_member(
    db: AsyncSession,
    ctx: AuthContext,
    user_id: str,
) -> User:
    """Reactivate a previously deactivated user."""
    if ctx.role not in (UserRole.OWNER.value, UserRole.ADMIN.value):
        raise ValidationFailed("You lack permission to reactivate users.")

    user = await _get_tenant_user(db, ctx.tenant_id, user_id, include_inactive=True)

    if ctx.role == UserRole.ADMIN.value and role_str(user.role) != UserRole.MEMBER.value:
        raise ValidationFailed("Admins can only reactivate members.")

    await db.execute(
        update(User)
        .where(User.id == user_id)
        .values(is_active=True)
    )
    await db.commit()
    await db.refresh(user)
    return user


async def _get_tenant_user(
    db: AsyncSession,
    tenant_id: str,
    user_id: str,
    include_inactive: bool = False,
) -> User:
    """Fetch user by ID, enforcing tenant isolation."""
    stmt = select(User).where(User.id == user_id).where(User.tenant_id == tenant_id)
    if not include_inactive:
        stmt = stmt.where(User.is_active.is_(True))
    res = await db.execute(stmt)
    user = res.scalar_one_or_none()
    if not user:
        raise NotFoundError(f"User {user_id} not found in this tenant.")
    return user
