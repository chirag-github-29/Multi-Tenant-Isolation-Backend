"""REST API endpoints for Project management with soft-delete & tenant isolation."""
from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, Permission, get_db, require_permission
from app.schemas.resource import (
    ActivityItem,
    ActivityPage,
    Page,
    PaginationParams,
    ProjectCreate,
    ProjectResponse,
    ProjectUpdate,
)
from app.services import projects as project_service

router = APIRouter(prefix="/projects", tags=["Projects"])


@router.get("", response_model=Page[ProjectResponse], summary="List tenant projects (paginated)")
async def list_projects(
    page: int = Query(default=1, ge=1, description="Page number"),
    limit: int = Query(default=10, ge=1, le=100, description="Items per page"),
    ctx: AuthContext = Depends(require_permission(Permission.READ)),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve active projects strictly scoped to the calling tenant organization."""
    params = PaginationParams(page=page, limit=limit)
    items, total = await project_service.list_projects(db, ctx.tenant_id, params)
    return Page.build([ProjectResponse.model_validate(p) for p in items], total, params)


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED, summary="Create project")
async def create_project(
    payload: ProjectCreate,
    ctx: AuthContext = Depends(require_permission(Permission.WRITE)),
    db: AsyncSession = Depends(get_db),
):
    """Create a new project isolated to the caller's tenant."""
    project = await project_service.create_project(db, ctx, payload)
    return ProjectResponse.model_validate(project)


@router.get("/{project_id}", response_model=ProjectResponse, summary="Get project by ID")
async def get_project(
    project_id: int,
    ctx: AuthContext = Depends(require_permission(Permission.READ)),
    db: AsyncSession = Depends(get_db),
):
    """Get project details, returning 404 if deleted or owned by another tenant."""
    project = await project_service.get_project(db, ctx.tenant_id, project_id)
    return ProjectResponse.model_validate(project)


@router.patch("/{project_id}", response_model=ProjectResponse, summary="Partially update a project")
async def patch_project(
    project_id: int,
    payload: ProjectUpdate,
    ctx: AuthContext = Depends(require_permission(Permission.WRITE)),
    db: AsyncSession = Depends(get_db),
):
    """Partially update project fields. Returns 404 if not found or soft-deleted."""
    project = await project_service.update_project(db, ctx, project_id, payload)
    return ProjectResponse.model_validate(project)


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Soft-delete project")
async def delete_project(
    project_id: int,
    ctx: AuthContext = Depends(require_permission(Permission.DELETE)),
    db: AsyncSession = Depends(get_db),
):
    """Soft delete a project (sets is_deleted=True without dropping row)."""
    await project_service.soft_delete_project(db, ctx, project_id)


@router.get("/{project_id}/activity", response_model=ActivityPage, summary="Project audit history")
async def get_project_activity(
    project_id: int,
    limit: int = Query(default=20, ge=1, le=100, description="Max items to return"),
    offset: int = Query(default=0, ge=0, description="Number of items to skip"),
    ctx: AuthContext = Depends(require_permission(Permission.READ)),
    db: AsyncSession = Depends(get_db),
):
    """Return the full audit history for a project, newest first."""
    logs, total = await project_service.get_project_activity(
        db, ctx.tenant_id, project_id, limit=limit, offset=offset
    )
    actor_names = await project_service.resolve_actor_names(db, ctx.tenant_id, logs)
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
        items=items, total=total, limit=limit, offset=offset, has_more=(offset + limit) < total
    )


@router.post("/{project_id}/restore", response_model=ProjectResponse, summary="Restore a soft-deleted project")
async def restore_project(
    project_id: int,
    ctx: AuthContext = Depends(require_permission(Permission.WRITE)),
    db: AsyncSession = Depends(get_db),
):
    """Restore a previously soft-deleted project. Returns 404 if it doesn't exist."""
    project = await project_service.restore_project(db, ctx, project_id)
    return ProjectResponse.model_validate(project)
