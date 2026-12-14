"""Task repository and business logic service."""
from typing import List, Optional, Tuple
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext
from app.core.errors import NotFoundError, ValidationFailed
from app.models.audit import AuditLog
from app.models.resource import Task, ProjectMember
from app.schemas.resource import PaginationParams, TaskCreate, TaskUpdate
from app.services.projects import (
    actor_type_id,
    get_project,
    stamp_updated_by,
    user_exists_in_tenant,
)


def _log(ctx: AuthContext, action: str, res_id: int, details: str, res_type: str = "task") -> AuditLog:
    """Helper to construct an AuditLog record for task/project operations."""
    at, aid = actor_type_id(ctx)
    return AuditLog(
        tenant_id=ctx.tenant_id,
        actor_type=at,
        actor_id=aid,
        action=action,
        resource_type=res_type,
        resource_id=str(res_id),
        details=details,
    )


async def _validate_assignee(db: AsyncSession, tenant_id: str, assignee_user_id: Optional[str]) -> None:
    if assignee_user_id and not await user_exists_in_tenant(db, tenant_id, assignee_user_id):
        raise ValidationFailed(f"assignee_user_id '{assignee_user_id}' is not a member of this tenant")


def _optional_task_filters(
    status_filter: Optional[str],
    assignee: Optional[str],
    overdue: bool,
    search: Optional[str],
    dialect_name: str = "",
) -> List:
    """Build optional WHERE clauses shared by count and select queries."""
    filters = []
    if status_filter:
        filters.append(Task.status == status_filter)
    if assignee:
        filters.append(Task.assignee_user_id == assignee)
    if overdue:
        filters.append(Task.due_date < func.now())
    if search:
        if dialect_name == "mysql":
            filters.append(
                text("MATCH(tasks.title, tasks.description) AGAINST (:search IN NATURAL LANGUAGE MODE)")
                .bindparams(search=search)
            )
        else:
            filters.append(Task.title.ilike(f"%{search}%"))
    return filters


async def list_tasks_for_project(
    db: AsyncSession,
    tenant_id: str,
    project_id: int,
    params: PaginationParams,
    status_filter: Optional[str] = None,
    assignee: Optional[str] = None,
    overdue: bool = False,
    search: Optional[str] = None,
) -> Tuple[List[Task], int]:
    """Paginated, non-deleted tasks under a project, tenant-scoped."""
    await get_project(db, tenant_id, project_id)

    _bind = getattr(db.sync_session, "bind", None)
    dialect_name = _bind.dialect.name if _bind is not None else ""
    optional_filters = _optional_task_filters(status_filter, assignee, overdue, search, dialect_name)

    base_where = [
        Task.tenant_id == tenant_id,
        Task.project_id == project_id,
        Task.is_deleted.is_(False),
        *optional_filters,
    ]

    total = (await db.execute(select(func.count(Task.id)).where(*base_where))).scalar() or 0
    if dialect_name == "mysql":
        order_terms = [Task.due_date.is_(None), Task.due_date.asc(), Task.created_at.desc()]
    else:
        order_terms = [Task.due_date.asc().nullslast(), Task.created_at.desc()]

    stmt = (
        select(Task)
        .where(*base_where)
        .order_by(*order_terms)
        .offset(params.offset)
        .limit(params.limit)
    )
    return list((await db.execute(stmt)).scalars().all()), total


async def get_task(db: AsyncSession, tenant_id: str, task_id: int) -> Task:
    """Retrieve a single active task by ID, verifying tenant isolation."""
    stmt = select(Task).where(Task.id == task_id, Task.tenant_id == tenant_id, Task.is_deleted.is_(False))
    task = (await db.execute(stmt)).scalar_one_or_none()
    if not task:
        raise NotFoundError(f"Task with ID {task_id} not found")
    return task


async def create_task(
    db: AsyncSession,
    ctx: AuthContext,
    project_id: int,
    payload: TaskCreate,
) -> Task:
    """Create a new task with project completion locking and auto-membership."""
    project = await get_project(db, ctx.tenant_id, project_id)
    if getattr(project, "status", None) in ["done", "completed"]:
        raise ValidationFailed("Cannot add tasks to a completed project. Completed projects are locked.")

    if ctx.user_id:
        member_stmt = select(ProjectMember).where(
            ProjectMember.project_id == project_id,
            ProjectMember.tenant_id == ctx.tenant_id,
            ProjectMember.user_id == ctx.user_id,
        )
        if not (await db.execute(member_stmt)).scalar_one_or_none():
            db.add(ProjectMember(project_id=project_id, tenant_id=ctx.tenant_id, user_id=ctx.user_id))
            await db.flush()

    await _validate_assignee(db, ctx.tenant_id, payload.assignee_user_id)
    actor_type, actor_id = actor_type_id(ctx)

    task = Task(
        tenant_id=ctx.tenant_id,
        project_id=project_id,
        title=payload.title.strip(),
        description=payload.description.strip() if payload.description else None,
        status=payload.status.value,
        priority=payload.priority.value,
        assignee_user_id=payload.assignee_user_id,
        due_date=payload.due_date,
        created_by_user_id=ctx.user_id,
        updated_by_actor_type=actor_type,
        updated_by_actor_id=actor_id,
        updated_by_user_id=ctx.user_id if actor_type == "user" else None,
    )
    db.add(task)
    await db.flush()

    db.add(_log(ctx, "task:create", task.id, f"Created task '{task.title}' in project {project_id}"))
    await db.commit()
    return task


async def update_task(
    db: AsyncSession,
    ctx: AuthContext,
    task_id: int,
    payload: TaskUpdate,
) -> Task:
    """Partial update. Writes an audit row listing changed fields."""
    task = await get_task(db, ctx.tenant_id, task_id)
    if task.project_id:
        parent = await get_project(db, ctx.tenant_id, task.project_id)
        if getattr(parent, "status", None) in ["done", "completed"]:
            raise ValidationFailed("Cannot modify tasks in a completed project. Completed projects are locked.")

    changes: List[str] = []

    def _apply(field: str, old_val, new_val):
        if new_val is not None and new_val != old_val:
            changes.append(f"{field}: '{old_val}' -> '{new_val}'")
            setattr(task, field, new_val)

    if payload.title is not None:
        _apply("title", task.title, payload.title.strip())

    if payload.description is not None:
        _apply("description", task.description or "", payload.description.strip())

    if payload.status is not None:
        if task.status == "done" and payload.status.value != "done":
            raise ValidationFailed("Once a task is Done, it cannot be undone.")
        _apply("status", task.status, payload.status.value)

    if payload.priority is not None:
        _apply("priority", task.priority, payload.priority.value)

    if payload.clear_assignee:
        if task.assignee_user_id is not None:
            changes.append(f"assignee_user_id: '{task.assignee_user_id}' -> None")
            task.assignee_user_id = None
    elif payload.assignee_user_id is not None and payload.assignee_user_id != task.assignee_user_id:
        await _validate_assignee(db, ctx.tenant_id, payload.assignee_user_id)
        _apply("assignee_user_id", task.assignee_user_id, payload.assignee_user_id)

    if payload.clear_due_date:
        if task.due_date is not None:
            changes.append(f"due_date: '{task.due_date}' -> None")
            task.due_date = None
    elif payload.due_date is not None:
        _apply("due_date", task.due_date, payload.due_date)

    if not changes:
        return task

    stamp_updated_by(task, ctx)
    db.add(_log(ctx, "task:update", task.id, "; ".join(changes)))

    # If all tasks in project are done, auto-mark project done
    if task.project_id and task.status == "done":
        check_stmt = select(func.count(Task.id)).where(
            Task.tenant_id == ctx.tenant_id,
            Task.project_id == task.project_id,
            Task.is_deleted.is_(False),
            Task.status != "done",
        )
        if (await db.execute(check_stmt)).scalar() == 0:
            proj = await get_project(db, ctx.tenant_id, task.project_id)
            if getattr(proj, "status", None) != "done":
                proj.status = "done"
                stamp_updated_by(proj, ctx)
                db.add(_log(ctx, "project:update", proj.id, "status: 'in_progress' -> 'done' (all tasks completed)", "project"))

    await db.commit()
    return task


async def soft_delete_task(db: AsyncSession, ctx: AuthContext, task_id: int) -> bool:
    """Soft-delete a task and log an audit entry."""
    task = await get_task(db, ctx.tenant_id, task_id)
    if task.project_id:
        parent = await get_project(db, ctx.tenant_id, task.project_id)
        if getattr(parent, "status", None) in ["done", "completed"]:
            raise ValidationFailed("Cannot delete tasks from a completed project. Completed projects are locked.")

    task.soft_delete()
    stamp_updated_by(task, ctx)
    db.add(_log(ctx, "task:delete", task.id, f"Soft-deleted task '{task.title}'"))
    await db.commit()
    return True


async def get_task_activity(
    db: AsyncSession,
    tenant_id: str,
    task_id: int,
    limit: int = 20,
    offset: int = 0,
) -> Tuple[List[AuditLog], int]:
    """Return paginated audit rows for a task, newest first, tenant-scoped."""
    await get_task(db, tenant_id, task_id)
    where_clause = (AuditLog.tenant_id == tenant_id, AuditLog.resource_type == "task", AuditLog.resource_id == str(task_id))
    total = (await db.execute(select(func.count(AuditLog.id)).where(*where_clause))).scalar() or 0
    stmt = select(AuditLog).where(*where_clause).order_by(AuditLog.created_at.desc()).offset(offset).limit(limit)
    return list((await db.execute(stmt)).scalars().all()), total
