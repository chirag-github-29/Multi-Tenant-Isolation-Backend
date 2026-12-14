"""Project repository and business logic service."""
from typing import Dict, List, Tuple
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext
from app.core.errors import NotFoundError, ValidationFailed
from app.models.api_key import ApiKey
from app.models.audit import AuditLog
from app.models.resource import Project, ProjectMember
from app.models.tenant import User
from app.schemas.resource import PaginationParams, ProjectCreate, ProjectUpdate


def actor_type_id(ctx: AuthContext) -> Tuple[str, str]:
    """Return (actor_type, actor_id) from an AuthContext (never literal 'api_key')."""
    if ctx.auth_type == "api_key":
        return ("api_key", ctx.api_key_id or ctx.user_id or "unknown")
    return ("user", ctx.user_id or "unknown")


def stamp_updated_by(obj, ctx: AuthContext) -> None:
    """Stamp updated_by audit columns on an entity."""
    actor_type, actor_id = actor_type_id(ctx)
    obj.updated_by_actor_type = actor_type
    obj.updated_by_actor_id = actor_id
    obj.updated_by_user_id = ctx.user_id if actor_type == "user" else None


async def user_exists_in_tenant(db: AsyncSession, tenant_id: str, user_id: str) -> bool:
    """Verify user belongs to tenant."""
    stmt = select(User.id).where(User.id == user_id, User.tenant_id == tenant_id)
    return (await db.execute(stmt)).scalar_one_or_none() is not None


async def resolve_actor_names_by_ids(
    db: AsyncSession,
    tenant_id: str,
    user_ids: set,
    key_ids: set,
) -> Dict[str, str]:
    """Resolve display names for users and API keys."""
    names: Dict[str, str] = {}
    if user_ids:
        stmt = select(User.id, User.email).where(User.id.in_(user_ids), User.tenant_id == tenant_id)
        for row in (await db.execute(stmt)).fetchall():
            names[row[0]] = row[1]
    if key_ids:
        stmt = select(ApiKey.id, ApiKey.name, ApiKey.prefix).where(ApiKey.id.in_(key_ids), ApiKey.tenant_id == tenant_id)
        for row in (await db.execute(stmt)).fetchall():
            names[row[0]] = f"{row[1]} ({row[2]})"
    return names


_actor_type_id = actor_type_id
_set_updated_by = stamp_updated_by


def _log(ctx: AuthContext, action: str, res_id: int, details: str) -> AuditLog:
    """Helper to construct an AuditLog record for project operations."""
    actor_type, actor_id = _actor_type_id(ctx)
    return AuditLog(
        tenant_id=ctx.tenant_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action=action,
        resource_type="project",
        resource_id=str(res_id),
        details=details,
    )


async def list_projects(
    db: AsyncSession,
    tenant_id: str,
    params: PaginationParams,
) -> Tuple[List[Project], int]:
    """Retrieve paginated active (non-deleted) projects strictly scoped to tenant."""
    base_where = (Project.tenant_id == tenant_id, Project.is_deleted.is_(False))
    total = (await db.execute(select(func.count(Project.id)).where(*base_where))).scalar() or 0

    stmt = (
        select(Project)
        .where(*base_where)
        .order_by(Project.created_at.desc())
        .offset(params.offset)
        .limit(params.limit)
    )
    res = await db.execute(stmt)
    return list(res.scalars().all()), total


async def get_project(
    db: AsyncSession,
    tenant_id: str,
    project_id: int,
) -> Project:
    """Retrieve a single active project by ID, verifying tenant isolation."""
    stmt = (
        select(Project)
        .where(Project.id == project_id, Project.tenant_id == tenant_id, Project.is_deleted.is_(False))
    )
    project = (await db.execute(stmt)).scalar_one_or_none()
    if not project:
        raise NotFoundError(f"Project with ID {project_id} not found")
    return project


async def create_project(
    db: AsyncSession,
    ctx: AuthContext,
    payload: ProjectCreate,
) -> Project:
    """Create a new project associated with the tenant."""
    actor_type, actor_id = _actor_type_id(ctx)

    project = Project(
        tenant_id=ctx.tenant_id,
        name=payload.name.strip(),
        description=payload.description.strip() if payload.description else None,
        status=getattr(payload, "status", None) or "in_progress",
        created_by_user_id=ctx.user_id,
        updated_by_actor_type=actor_type,
        updated_by_actor_id=actor_id,
        updated_by_user_id=ctx.user_id if actor_type == "user" else None,
    )
    db.add(project)
    await db.flush()

    if ctx.user_id:
        db.add(ProjectMember(project_id=project.id, tenant_id=ctx.tenant_id, user_id=ctx.user_id))

    db.add(_log(ctx, "project:create", project.id, f"Created project '{project.name}'"))
    await db.commit()
    return project


async def update_project(
    db: AsyncSession,
    ctx: AuthContext,
    project_id: int,
    payload: ProjectUpdate,
) -> Project:
    """Update project details with tenant scoping and audit changes."""
    project = await get_project(db, ctx.tenant_id, project_id)
    changes: List[str] = []

    if payload.name is not None:
        new_name = payload.name.strip()
        if new_name != project.name:
            changes.append(f"name: '{project.name}' -> '{new_name}'")
            project.name = new_name

    if payload.description is not None:
        new_desc = payload.description.strip()
        old_desc = project.description or ""
        if new_desc != old_desc:
            changes.append(f"description: '{old_desc}' -> '{new_desc}'")
            project.description = new_desc

    if getattr(payload, "status", None) is not None:
        new_status = payload.status.lower().strip()
        curr_status = getattr(project, "status", "in_progress") or "in_progress"
        if curr_status in ["done", "completed"] and new_status not in ["done", "completed"]:
            raise ValidationFailed("Once a project is Done, it cannot be undone.")
        if new_status != curr_status:
            changes.append(f"status: '{curr_status}' -> '{new_status}'")
            project.status = new_status

    if not changes:
        return project

    _set_updated_by(project, ctx)
    db.add(_log(ctx, "project:update", project.id, "; ".join(changes)))
    await db.commit()
    return project


async def soft_delete_project(
    db: AsyncSession,
    ctx: AuthContext,
    project_id: int,
) -> bool:
    """Soft-delete project by setting is_deleted=True and logging audit."""
    project = await get_project(db, ctx.tenant_id, project_id)
    project.soft_delete()
    _set_updated_by(project, ctx)
    db.add(_log(ctx, "project:delete", project.id, f"Soft-deleted project '{project.name}'"))
    await db.commit()
    return True


async def get_project_activity(
    db: AsyncSession,
    tenant_id: str,
    project_id: int,
    limit: int = 20,
    offset: int = 0,
) -> Tuple[List[AuditLog], int]:
    """Return paginated audit rows for a project, newest first."""
    await get_project(db, tenant_id, project_id)

    base_where = (
        AuditLog.tenant_id == tenant_id,
        AuditLog.resource_type == "project",
        AuditLog.resource_id == str(project_id),
    )
    total = (await db.execute(select(func.count(AuditLog.id)).where(*base_where))).scalar() or 0

    stmt = (
        select(AuditLog)
        .where(*base_where)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .offset(offset)
        .limit(limit)
    )
    res = await db.execute(stmt)
    return list(res.scalars().all()), total


async def resolve_project_names(
    db: AsyncSession,
    tenant_id: str,
    items: list,
) -> Dict[str, str]:
    """Return {actor_id: display_name} for a list of Project or ProjectResponse items."""
    user_ids, key_ids = set(), set()
    for p in items:
        actor_type = getattr(p, "updated_by_actor_type", None)
        actor_id = getattr(p, "updated_by_actor_id", None)
        created_by = getattr(p, "created_by_user_id", None)
        if actor_type == "user" and actor_id:
            user_ids.add(actor_id)
        elif actor_type == "api_key" and actor_id:
            key_ids.add(actor_id)
        elif not actor_id and created_by:
            user_ids.add(created_by)

    return await resolve_actor_names_by_ids(db, tenant_id, user_ids, key_ids)


async def resolve_actor_names(
    db: AsyncSession,
    tenant_id: str,
    logs: List[AuditLog],
) -> Dict[str, str]:
    """Return a mapping of actor_id -> display name for the given audit rows."""
    user_ids = {l.actor_id for l in logs if l.actor_type == "user"}
    key_ids = {l.actor_id for l in logs if l.actor_type == "api_key"}
    return await resolve_actor_names_by_ids(db, tenant_id, user_ids, key_ids)


async def restore_project(
    db: AsyncSession,
    ctx: AuthContext,
    project_id: int,
) -> Project:
    """Restore a soft-deleted project, scoped to tenant."""
    stmt = select(Project).where(
        Project.id == project_id, Project.tenant_id == ctx.tenant_id
    )
    project = (await db.execute(stmt)).scalar_one_or_none()
    if not project:
        raise NotFoundError(f"Project with ID {project_id} not found")

    project.restore()
    _set_updated_by(project, ctx)
    db.add(_log(ctx, "project:restore", project_id, f"Restored project '{project.name}'"))
    await db.commit()
    return project
