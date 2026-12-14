"""HTMX endpoints for per-project tasks: board, creation, interactive status update, and deletion."""
from datetime import datetime
from typing import Optional
from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response, status, Query
from fastapi.responses import HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, Permission, get_db
from app.core.errors import NotFoundError, ValidationFailed
from app.schemas.resource import PaginationParams, TaskCreate, TaskPriority, TaskResponse, TaskStatus, TaskUpdate
from app.services import tasks as task_service
from app.services.projects import get_project, resolve_project_names
from app.ui import templates, ui_context, ui_require

router = APIRouter(prefix="/ui/tasks", tags=["ui"], include_in_schema=False)


def _parse_iso_date(date_str: Optional[str]) -> Optional[datetime]:
    if date_str:
        try:
            return datetime.fromisoformat(date_str)
        except Exception:
            pass
    return None


async def _assert_task_editable(db: AsyncSession, tenant_id: str, task) -> None:
    if task.status == "done":
        raise HTTPException(status_code=400, detail="Completed tasks are locked and cannot be edited")
    if task.project_id:
        parent = await get_project(db, tenant_id, task.project_id)
        if getattr(parent, "status", None) in ["done", "completed"]:
            raise HTTPException(status_code=400, detail="Completed projects are locked and cannot be edited")


async def _render_task_row(
    request: Request,
    db: AsyncSession,
    ctx: AuthContext,
    task,
    template: str = "components/task_row.html",
    reswap: Optional[str] = None,
) -> Response:
    task_res = TaskResponse.model_validate(task)
    actor_names = await resolve_project_names(db, ctx.tenant_id, [task_res])
    resp = templates.TemplateResponse(
        request,
        template,
        {
            "t": task_res,
            "actor_names": actor_names,
            "ctx": ctx,
            "can_delete": ctx.has(Permission.DELETE),
            "can_write": ctx.has(Permission.WRITE),
        },
    )
    if reswap:
        resp.headers["HX-Reswap"] = reswap
    return resp


def _render_tasks_page(request: Request, ctx: AuthContext, tasks: list, actor_names: dict, project_id: int, page: int, total: int) -> Response:
    return templates.TemplateResponse(
        request,
        "tasks.html",
        {
            "ctx": ctx,
            "tenant": ctx.tenant,
            "user": ctx.user,
            "tasks": tasks,
            "actor_names": actor_names,
            "project_id": project_id,
            "page": page,
            "has_more": total > page * 50,
            "can_delete": ctx.has(Permission.DELETE),
            "can_write": ctx.has(Permission.WRITE),
        },
    )


@router.get("/{project_id}", response_class=HTMLResponse)
async def board(
    project_id: int,
    request: Request,
    ctx: AuthContext = Depends(ui_context),
    db: AsyncSession = Depends(get_db),
    page: int = Query(1, ge=1),
):
    """Render the task board for a project."""
    try:
        items, total = await task_service.list_tasks_for_project(
            db, ctx.tenant_id, project_id, PaginationParams(page=page, limit=50),
            None, None, False, None,
        )
    except NotFoundError:
        return templates.TemplateResponse(
            request,
            "404.html",
            {"ctx": ctx, "tenant": ctx.tenant, "user": ctx.user, "message": "Project not found"},
            status_code=status.HTTP_404_NOT_FOUND,
        )

    task_responses = [TaskResponse.model_validate(t) for t in items]
    actor_names = await resolve_project_names(db, ctx.tenant_id, task_responses)
    return _render_tasks_page(request, ctx, task_responses, actor_names, project_id, page, total)


@router.post("/{project_id}", response_class=HTMLResponse)
async def create_task_htmx(
    project_id: int,
    request: Request,
    title: str = Form(...),
    description: str = Form(""),
    priority: str = Form("medium"),
    status_val: str = Form("todo", alias="status"),
    due_date_str: Optional[str] = Form(None, alias="due_date"),
    ctx: AuthContext = Depends(ui_require(Permission.WRITE)),
    db: AsyncSession = Depends(get_db),
):
    """HTMX endpoint: create a new task under project and return table row."""
    clean_title = title.strip()
    if not clean_title:
        raise HTTPException(status_code=400, detail="Task title is required")

    try:
        priority_enum = TaskPriority(priority.lower())
    except ValueError:
        priority_enum = TaskPriority.MEDIUM

    try:
        status_enum = TaskStatus(status_val.lower())
    except ValueError:
        status_enum = TaskStatus.TODO

    payload = TaskCreate(
        title=clean_title,
        description=description.strip() if description else None,
        priority=priority_enum,
        status=status_enum,
        due_date=_parse_iso_date(due_date_str),
    )
    task = await task_service.create_task(db, ctx, project_id, payload)
    return await _render_task_row(request, db, ctx, task)


@router.post("/{task_id}/status")
async def update_task_status_htmx(
    task_id: int,
    request: Request,
    status: Optional[str] = Form(None),
    status_val: Optional[str] = Form(None, alias="status"),
    ctx: AuthContext = Depends(ui_require(Permission.WRITE)),
    db: AsyncSession = Depends(get_db),
):
    """HTMX endpoint: update task status (accessible to Members and Admins/Owners)."""
    raw_status = status or status_val or request.query_params.get("status")
    if not raw_status:
        try:
            form = await request.form()
            raw_status = form.get("status")
        except Exception:
            pass
    if not raw_status:
        try:
            body = await request.json()
            raw_status = body.get("status")
        except Exception:
            pass

    if not raw_status:
        raise HTTPException(status_code=400, detail="Status parameter is required")

    try:
        status_enum = TaskStatus(str(raw_status).lower().strip())
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid task status '{raw_status}'")

    try:
        task = await task_service.update_task(
            db, ctx, task_id, TaskUpdate(status=status_enum)
        )
    except ValidationFailed:
        task = await task_service.get_task(db, ctx.tenant_id, task_id)
        return await _render_task_row(request, db, ctx, task, reswap="outerHTML")

    if task.project_id:
        parent = await get_project(db, ctx.tenant_id, task.project_id)
        if getattr(parent, "status", None) in ["done", "completed"]:
            resp = Response(status_code=200)
            resp.headers["HX-Refresh"] = "true"
            return resp

    if request.headers.get("HX-Target") == "task-board" or "tasks" in request.headers.get("HX-Current-URL", ""):
        resp = Response(status_code=200)
        resp.headers["HX-Refresh"] = "true"
        return resp

    return await _render_task_row(request, db, ctx, task)


@router.delete("/{task_id}", dependencies=[Depends(ui_require(Permission.DELETE))])
async def delete_task_htmx(
    task_id: int,
    request: Request,
    ctx: AuthContext = Depends(ui_context),
    db: AsyncSession = Depends(get_db),
):
    """HTMX endpoint: delete task (Owner/Admin only)."""
    task = await task_service.get_task(db, ctx.tenant_id, task_id)
    project_id = task.project_id
    await task_service.soft_delete_task(db, ctx, task_id)

    if request.headers.get("HX-Target") == "task-board":
        items, total = await task_service.list_tasks_for_project(
            db, ctx.tenant_id, project_id, PaginationParams(page=1, limit=50),
            None, None, False, None,
        )
        task_responses = [TaskResponse.model_validate(t) for t in items]
        actor_names = await resolve_project_names(db, ctx.tenant_id, task_responses)
        return _render_tasks_page(request, ctx, task_responses, actor_names, project_id, 1, total)

    return Response(status_code=200)


@router.get("/{task_id}/edit", response_class=HTMLResponse)
async def edit_task_row(
    task_id: int,
    request: Request,
    ctx: AuthContext = Depends(ui_require(Permission.WRITE)),
    db: AsyncSession = Depends(get_db),
):
    """Render inline edit row for a task (forbidden if task or project is Done)."""
    task = await task_service.get_task(db, ctx.tenant_id, task_id)
    await _assert_task_editable(db, ctx.tenant_id, task)
    return await _render_task_row(request, db, ctx, task, template="components/task_edit_row.html")


@router.get("/{task_id}/cancel-edit", response_class=HTMLResponse)
async def cancel_edit_task_row(
    task_id: int,
    request: Request,
    ctx: AuthContext = Depends(ui_context),
    db: AsyncSession = Depends(get_db),
):
    """Cancel inline editing and return regular task row."""
    task = await task_service.get_task(db, ctx.tenant_id, task_id)
    return await _render_task_row(request, db, ctx, task)


@router.post("/{task_id}/edit", response_class=HTMLResponse)
async def update_task_htmx(
    task_id: int,
    request: Request,
    title: str = Form(...),
    description: Optional[str] = Form(""),
    priority: str = Form("medium"),
    due_date_str: Optional[str] = Form(None, alias="due_date"),
    ctx: AuthContext = Depends(ui_require(Permission.WRITE)),
    db: AsyncSession = Depends(get_db),
):
    """HTMX endpoint: update task details (title, description, priority, due date)."""
    clean_title = title.strip()
    if not clean_title:
        raise HTTPException(status_code=400, detail="Task title is required")

    task = await task_service.get_task(db, ctx.tenant_id, task_id)
    await _assert_task_editable(db, ctx.tenant_id, task)

    try:
        priority_enum = TaskPriority(priority.lower())
    except ValueError:
        priority_enum = TaskPriority.MEDIUM

    payload = TaskUpdate(
        title=clean_title,
        description=description.strip() if description else None,
        priority=priority_enum,
        due_date=_parse_iso_date(due_date_str),
        clear_due_date=due_date_str == "",
    )

    updated_task = await task_service.update_task(db, ctx, task_id, payload)

    if "tasks" in request.headers.get("HX-Current-URL", "") or request.headers.get("HX-Target") == "task-board":
        resp = Response(status_code=200)
        resp.headers["HX-Refresh"] = "true"
        return resp

    return await _render_task_row(request, db, ctx, updated_task)
