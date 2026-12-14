"""REST API endpoints for Task management, nested under Projects with tenant isolation."""
from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, Permission, get_db, require_permission
from app.schemas.resource import (
    ActivityItem,
    ActivityPage,
    Page,
    PaginationParams,
    TaskCreate,
    TaskResponse,
    TaskUpdate,
)
from app.services import tasks as task_service
from app.services.projects import resolve_actor_names

router = APIRouter(tags=["Tasks"])


@router.get(
    "/projects/{project_id}/tasks",
    response_model=Page[TaskResponse],
    summary="List tasks in a project (paginated)",
)
async def list_tasks(
    project_id: int,
    page: int = Query(default=1, ge=1, description="Page number"),
    limit: int = Query(default=10, ge=1, le=100, description="Items per page"),
    status_filter: str | None = Query(None, alias="status"),
    assignee: str | None = None,
    overdue: bool = False,
    search: str | None = None,
    ctx: AuthContext = Depends(require_permission(Permission.READ)),
    db: AsyncSession = Depends(get_db),
):
    """List active tasks under a project. 404 if the project doesn't exist,
    is soft-deleted, or belongs to another tenant."""
    params = PaginationParams(page=page, limit=limit)
    items, total = await task_service.list_tasks_for_project(
        db, ctx.tenant_id, project_id, params, status_filter, assignee, overdue, search
    )
    return Page.build([TaskResponse.model_validate(t) for t in items], total, params)


@router.post(
    "/projects/{project_id}/tasks",
    response_model=TaskResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a task under a project",
)
async def create_task(
    project_id: int,
    payload: TaskCreate,
    ctx: AuthContext = Depends(require_permission(Permission.WRITE)),
    db: AsyncSession = Depends(get_db),
):
    """Create a task. 404 if project doesn't exist; 422 if assignee invalid."""
    task = await task_service.create_task(db, ctx, project_id, payload)
    return TaskResponse.model_validate(task)


@router.get(
    "/tasks/{task_id}",
    response_model=TaskResponse,
    summary="Get task by ID",
)
async def get_task(
    task_id: int,
    ctx: AuthContext = Depends(require_permission(Permission.READ)),
    db: AsyncSession = Depends(get_db),
):
    """Get task details, returning 404 if deleted or owned by another tenant."""
    task = await task_service.get_task(db, ctx.tenant_id, task_id)
    return TaskResponse.model_validate(task)


@router.patch(
    "/tasks/{task_id}",
    response_model=TaskResponse,
    summary="Partially update a task",
)
async def patch_task(
    task_id: int,
    payload: TaskUpdate,
    ctx: AuthContext = Depends(require_permission(Permission.WRITE)),
    db: AsyncSession = Depends(get_db),
):
    """Partially update task fields. 404 if not found; 422 if assignee invalid."""
    task = await task_service.update_task(db, ctx, task_id, payload)
    return TaskResponse.model_validate(task)


@router.delete(
    "/tasks/{task_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Soft-delete a task",
)
async def delete_task(
    task_id: int,
    ctx: AuthContext = Depends(require_permission(Permission.DELETE)),
    db: AsyncSession = Depends(get_db),
):
    """Soft delete a task (sets is_deleted=True without dropping the row)."""
    await task_service.soft_delete_task(db, ctx, task_id)


@router.get(
    "/tasks/{task_id}/activity",
    response_model=ActivityPage,
    summary="Task audit history",
)
async def task_activity(
    task_id: int,
    limit: int = Query(default=20, ge=1, le=100, description="Max items to return"),
    offset: int = Query(default=0, ge=0, description="Number of items to skip"),
    ctx: AuthContext = Depends(require_permission(Permission.READ)),
    db: AsyncSession = Depends(get_db),
):
    """Return the paginated audit history for a task, newest first."""
    logs, total = await task_service.get_task_activity(
        db, ctx.tenant_id, task_id, limit=limit, offset=offset
    )
    actor_names = await resolve_actor_names(db, ctx.tenant_id, logs)
    items = [
        ActivityItem(
            action=log.action,
            actor_type=log.actor_type,
            actor_name=actor_names.get(log.actor_id, log.actor_id),
            details=log.details,
            created_at=log.created_at,
        )
        for log in logs
    ]
    return ActivityPage(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
        has_more=(offset + limit) < total,
    )
