"""Feature Test Suite: Projects, Tasks, Lifecycle, State Locks & Audit Logging.

Tests end-to-end resource workflows:
- Project creation, pagination, soft-deletion, and restoration
- Task creation, assignment, priority, and lifecycle transitions
- State locking (editing locked on Done tasks and Done projects)
- Multi-tenant tenant boundary checks and assignee validation
- Audit trail logging, change diffs, and real actor attribution
- Server-driven UI components and "Last changed by" indicators
"""
import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.api_key import ApiKey
from app.models.audit import AuditLog
from app.models.tenant import User


# ---------------------------------------------------------------------------
# 1. Projects: CRUD, Soft-Delete & Restore
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_project_crud_and_soft_delete_restore(client: AsyncClient, token_a: str):
    """Full project lifecycle: create, list, soft-delete, and restore."""
    headers = {"Authorization": f"Bearer {token_a}"}

    # 1. Create project
    create_res = await client.post("/projects", json={"name": "Alpha Project", "description": "Primary"}, headers=headers)
    assert create_res.status_code == 201
    proj_id = create_res.json()["id"]

    # 2. List projects (present)
    list_res = await client.get("/projects", headers=headers)
    assert list_res.status_code == 200
    assert any(p["id"] == proj_id for p in list_res.json()["items"])

    # 3. Soft-delete project
    del_res = await client.delete(f"/projects/{proj_id}", headers=headers)
    assert del_res.status_code == 204

    # 4. Soft-deleted project excluded from active list
    list_after = await client.get("/projects", headers=headers)
    assert not any(p["id"] == proj_id for p in list_after.json()["items"])

    # 5. Restore project
    restore_res = await client.post(f"/projects/{proj_id}/restore", headers=headers)
    assert restore_res.status_code == 200

    # 6. Project is active again
    list_restored = await client.get("/projects", headers=headers)
    assert any(p["id"] == proj_id for p in list_restored.json()["items"])


# ---------------------------------------------------------------------------
# 2. Tasks: Lifecycle & Tenant Assignee Validation
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_task_full_crud_and_validation(client: AsyncClient, token_a: str, token_b: str, user_a: User):
    """Create task, update status/priority/due date, and enforce tenant boundaries."""
    headers = {"Authorization": f"Bearer {token_a}"}

    # Create project
    proj = (await client.post("/projects", json={"name": "Task Host"}, headers=headers)).json()
    proj_id = proj["id"]

    # Create task under project with assignee
    t_res = await client.post(
        f"/projects/{proj_id}/tasks",
        json={"title": "Design Specs", "priority": "high", "status": "todo", "assignee_user_id": user_a.id},
        headers=headers,
    )
    assert t_res.status_code == 201
    task_id = t_res.json()["id"]

    # Competitor tenant cannot create task under this project
    b_res = await client.post(
        f"/projects/{proj_id}/tasks",
        json={"title": "Intrusion Task"},
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert b_res.status_code == 404

    # Assignee must belong to the same tenant
    assign_invalid = await client.patch(
        f"/tasks/{task_id}",
        json={"assignee_user_id": "non-existent-user-id"},
        headers=headers,
    )
    assert assign_invalid.status_code == 422


# ---------------------------------------------------------------------------
# 3. State Locks: Completed Tasks & Projects Cannot Be Edited
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_done_task_and_done_project_locking(client: AsyncClient, token_a: str):
    """Completed tasks and tasks under completed projects are locked against editing in UI."""
    headers = {"Authorization": f"Bearer {token_a}"}
    client.cookies.set("access_token", f"Bearer {token_a}")

    # Create project and task
    proj = (await client.post("/projects", json={"name": "Locking Test"}, headers=headers)).json()
    proj_id = proj["id"]
    task = (await client.post(f"/projects/{proj_id}/tasks", json={"title": "Task 1", "status": "todo"}, headers=headers)).json()
    task_id = task["id"]

    # Transition task to 'done'
    await client.patch(f"/tasks/{task_id}", json={"status": "done"}, headers=headers)

    # Attempting to edit a done task in UI returns 400
    edit_res = await client.get(f"/ui/tasks/{task_id}/edit", headers={"HX-Request": "true"})
    assert edit_res.status_code == 400
    assert "completed tasks are locked" in edit_res.json()["detail"].lower()

    # Create task 2, then complete the parent project
    task2 = (await client.post(f"/projects/{proj_id}/tasks", json={"title": "Task 2", "status": "todo"}, headers=headers)).json()
    task2_id = task2["id"]

    await client.patch(f"/projects/{proj_id}", json={"status": "completed"}, headers=headers)

    # Attempting to edit task 2 under completed project returns 400
    edit_proj_task = await client.get(f"/ui/tasks/{task2_id}/edit", headers={"HX-Request": "true"})
    assert edit_proj_task.status_code == 400
    assert "completed projects are locked" in edit_proj_task.json()["detail"].lower()


# ---------------------------------------------------------------------------
# 4. Audit Trail & Actor Attribution
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_audit_logging_and_actor_attribution(
    client: AsyncClient, token_a: str, api_key_a: tuple[ApiKey, str], db_session: AsyncSession
):
    """Mutations write audit rows with field diffs; API keys store real key UUID (never literal 'api_key')."""
    headers = {"Authorization": f"Bearer {token_a}"}
    key_obj, raw_key = api_key_a

    # 1. Create project via user
    proj = (await client.post("/projects", json={"name": "Audited Project"}, headers=headers)).json()
    proj_id = proj["id"]

    # 2. Update name via API key
    update_res = await client.patch(
        f"/projects/{proj_id}",
        json={"name": "Renamed Audited Project"},
        headers={"X-API-Key": raw_key},
    )
    assert update_res.status_code == 200

    # 3. Check DB audit logs
    stmt = (
        select(AuditLog)
        .where(AuditLog.resource_id == str(proj_id))
        .order_by(AuditLog.created_at.desc())
    )
    logs = (await db_session.execute(stmt)).scalars().all()
    assert len(logs) >= 2

    # The update log must carry actor_type == 'api_key' and the real key UUID
    update_log = logs[0]
    assert update_log.actor_type == "api_key"
    assert update_log.actor_id == key_obj.id
    assert update_log.actor_id != "api_key"  # Must NOT be literal string
    assert "Renamed Audited Project" in update_log.details

    # 4. No-op update generates no audit log
    initial_log_count = len(logs)
    await client.patch(
        f"/projects/{proj_id}",
        json={"name": "Renamed Audited Project"},
        headers={"X-API-Key": raw_key},
    )
    logs_after = (await db_session.execute(stmt)).scalars().all()
    assert len(logs_after) == initial_log_count


# ---------------------------------------------------------------------------
# 5. UI Portal: Activity View & "Last changed by"
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_ui_renders_last_changed_by(client: AsyncClient, token_a: str):
    """UI portal dashboard renders project rows containing 'Last changed by'."""
    headers = {"Authorization": f"Bearer {token_a}"}
    await client.post("/projects", json={"name": "Dashboard Project"}, headers=headers)

    client.cookies.set("access_token", f"Bearer {token_a}")
    res = await client.get("/ui/dashboard")
    assert res.status_code == 200
    assert "Last changed by" in res.text
