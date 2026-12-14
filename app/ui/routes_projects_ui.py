"""HTMX endpoints for paginated project tables, detail pages, and soft-delete row swaps."""
from typing import Optional
from fastapi import APIRouter, Depends, Form, Request, status
from fastapi.responses import HTMLResponse, Response
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, Permission, get_db
from app.core.errors import NotFoundError, ValidationFailed
from app.schemas.resource import (
    ActivityItem,
    Page,
    PaginationParams,
    ProjectCreate,
    ProjectResponse,
    ProjectUpdate,
    TaskResponse,
)
from app.services import projects as project_service
from app.services import tasks as task_service
from app.ui import require_htmx, templates, ui_context, ui_require

router = APIRouter(prefix="/ui/projects", tags=["ui"], include_in_schema=False)
PAGE_SIZE = 10


async def _panel(request: Request, ctx: AuthContext, db: AsyncSession, page: int):
    params = PaginationParams(page=page, limit=PAGE_SIZE)
    items, total = await project_service.list_projects(db, ctx.tenant_id, params)
    project_responses = [ProjectResponse.model_validate(p) for p in items]

    actor_names = await project_service.resolve_project_names(db, ctx.tenant_id, project_responses)

    return templates.TemplateResponse(
        request,
        "components/projects_table.html",
        {
            "page": Page.build(project_responses, total, params),
            "can_delete": ctx.has(Permission.DELETE),
            "actor_names": actor_names,
        },
    )


@router.get("", response_class=HTMLResponse)
async def project_panel(
    request: Request,
    page: int = 1,
    ctx: AuthContext = Depends(ui_context),
    db: AsyncSession = Depends(get_db),
):
    return await _panel(request, ctx, db, max(1, min(page, 1_000_000)))


@router.post("", response_class=HTMLResponse, dependencies=[Depends(require_htmx)])
async def create_project(
    request: Request,
    name: str = Form(...),
    description: str = Form(""),
    ctx: AuthContext = Depends(ui_require(Permission.WRITE)),
    db: AsyncSession = Depends(get_db),
):
    try:
        payload = ProjectCreate(name=name, description=description or None)
    except ValidationError:
        raise ValidationFailed("Enter a project name of 1 to 120 characters") from None
    await project_service.create_project(db, ctx, payload)
    return await _panel(request, ctx, db, 1)


@router.delete("/{project_id}", dependencies=[Depends(require_htmx)])
async def delete_project(
    project_id: int,
    ctx: AuthContext = Depends(ui_require(Permission.DELETE)),
    db: AsyncSession = Depends(get_db),
):
    await project_service.soft_delete_project(db, ctx, project_id)
    return Response(status_code=200)  # empty body: HTMX swaps the row out


@router.get("/{project_id}", response_class=HTMLResponse)
async def project_detail(
    project_id: int,
    request: Request,
    offset: int = 0,
    ctx: AuthContext = Depends(ui_context),
    db: AsyncSession = Depends(get_db),
):
    """Project detail page with full activity list (paginated via HTMX load-more)."""
    try:
        project = await project_service.get_project(db, ctx.tenant_id, project_id)
    except NotFoundError:
        return templates.TemplateResponse(
            request,
            "404.html",
            {
                "ctx": ctx,
                "tenant": ctx.tenant,
                "user": ctx.user,
                "message": "Project not found",
            },
            status_code=status.HTTP_404_NOT_FOUND,
        )

    limit = 20
    try:
        logs, total = await project_service.get_project_activity(
            db, ctx.tenant_id, project_id, limit=limit, offset=offset
        )
    except NotFoundError:
        logs, total = [], 0

    actor_names = await project_service.resolve_actor_names(db, ctx.tenant_id, logs)

    activity_items = [
        ActivityItem(
            action=log.action,
            actor_type=log.actor_type,
            actor_name=actor_names.get(log.actor_id, log.actor_id),
            details=log.details,
            created_at=log.created_at,
        )
        for log in logs
    ]

    has_more = (offset + limit) < total

    # If this is an HTMX pagination request, return just the fragment
    if request.headers.get("HX-Request"):
        return templates.TemplateResponse(
            request,
            "components/activity_fragment.html",
            {
                "project": project,
                "activity": activity_items,
                "total": total,
                "offset": offset,
                "limit": limit,
                "has_more": has_more,
            },
        )

    task_items, task_total = await task_service.list_tasks_for_project(
        db, ctx.tenant_id, project_id, PaginationParams(page=1, limit=50)
    )
    tasks = [TaskResponse.model_validate(t) for t in task_items]
    task_actor_names = await project_service.resolve_project_names(db, ctx.tenant_id, tasks)
    actor_names.update(task_actor_names)

    return templates.TemplateResponse(
        request,
        "project_detail.html",
        {
            "ctx": ctx,
            "tenant": ctx.tenant,
            "user": ctx.user,
            "project": project,
            "tasks": tasks,
            "task_total": task_total,
            "actor_names": actor_names,
            "activity": activity_items,
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "can_delete": ctx.has(Permission.DELETE),
            "can_write": ctx.has(Permission.WRITE),
        },
    )


@router.post("/{project_id}/status")
async def update_project_status(
    project_id: int,
    request: Request,
    status: Optional[str] = Form(None),
    ctx: AuthContext = Depends(ui_require(Permission.WRITE)),
    db: AsyncSession = Depends(get_db),
):
    """HTMX endpoint: update project status (accessible to Member, Admin, Owner).
    Once marked Done/Completed, cannot be undone."""
    raw_status = status
    if not raw_status:
        try:
            form = await request.form()
            raw_status = form.get("status")
        except Exception:
            pass
    if not raw_status:
        raw_status = request.query_params.get("status") or "done"

    clean_status = str(raw_status).lower().strip()
    await project_service.update_project(
        db, ctx, project_id, ProjectUpdate(status=clean_status)
    )

    response = Response(status_code=200)
    response.headers["HX-Refresh"] = "true"
    return response


@router.post("/{project_id}/edit")
async def edit_project(
    project_id: int,
    request: Request,
    name: str = Form(...),
    description: Optional[str] = Form(""),
    ctx: AuthContext = Depends(ui_require(Permission.WRITE)),
    db: AsyncSession = Depends(get_db),
):
    """HTMX endpoint: update project name and description (prevented if completed)."""
    clean_name = name.strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="Project name cannot be empty")

    project = await project_service.get_project(db, ctx.tenant_id, project_id)
    if getattr(project, "status", None) in ["done", "completed"]:
        raise HTTPException(status_code=400, detail="Completed projects are locked and cannot be edited")

    await project_service.update_project(
        db, ctx, project_id, ProjectUpdate(name=clean_name, description=description.strip() if description else None)
    )

    response = Response(status_code=200)
    response.headers["HX-Refresh"] = "true"
    return response
