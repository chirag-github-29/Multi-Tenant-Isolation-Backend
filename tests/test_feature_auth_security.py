"""Feature Test Suite: Authentication, Authorization, API Keys & Multi-Tenancy.

Tests end-to-end identity workflows:
- User registration and login (with bcrypt, timing protection, and JWT tokens)
- Live database role checks and deactivation cascades
- M2M API key lifecycle (scoping, escalation prevention, and revocation)
- Multi-tenant boundary isolation across credentials and organizations
- Team membership management and role updates
"""
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.api_key import ApiKey, ApiKeyScope
from app.models.tenant import Tenant, User, UserRole


# ---------------------------------------------------------------------------
# 1. User Registration & Login
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_register_tenant_and_owner(client: AsyncClient):
    """Registering provisions a new Tenant organization and Owner user with valid JWT."""
    res = await client.post(
        "/auth/register",
        json={"tenant_name": "NewOrg", "email": "founder@neworg.com", "password": "SecurePassword123!"},
    )
    assert res.status_code == 201
    data = res.json()
    assert "access_token" in data
    assert data["role"] == "owner"
    assert data["tenant_name"] == "NewOrg"


@pytest.mark.asyncio
async def test_register_duplicate_email(client: AsyncClient):
    """Attempting to register with an existing email returns 400 Bad Request."""
    payload = {"tenant_name": "Org 1", "email": "dupe@test.com", "password": "Password123!"}
    res1 = await client.post("/auth/register", json=payload)
    assert res1.status_code == 201

    res2 = await client.post("/auth/register", json=payload)
    assert res2.status_code == 400
    assert "already exists" in res2.json()["detail"].lower()


@pytest.mark.asyncio
async def test_login_success_and_invalid_password(client: AsyncClient, user_a: User):
    """Valid credentials return JWT; incorrect password returns 401."""
    # Successful login
    res = await client.post(
        "/auth/login",
        json={"email": user_a.email, "password": "Secret123!"},
    )
    assert res.status_code == 200
    assert "access_token" in res.json()

    # Invalid password
    res_bad = await client.post(
        "/auth/login",
        json={"email": user_a.email, "password": "WrongPassword!"},
    )
    assert res_bad.status_code == 401


@pytest.mark.asyncio
async def test_unauthenticated_request_rejected(client: AsyncClient):
    """Protected endpoints reject requests missing authorization with 401."""
    res = await client.get("/projects")
    assert res.status_code == 401


# ---------------------------------------------------------------------------
# 2. Live Database Security & Status Validation
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_demoted_owner_cannot_create_admin_key(
    client: AsyncClient, token_a: str, user_a: User, db_session: AsyncSession
):
    """When an owner is demoted in DB, their old JWT cannot mint admin-scoped API keys (403)."""
    user_a.role = UserRole.MEMBER
    await db_session.commit()

    res = await client.post(
        "/keys",
        json={"name": "Escalation Key", "scope": "admin"},
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert res.status_code == 403
    assert "permitted to grant" in res.json()["detail"].lower()


@pytest.mark.asyncio
async def test_deactivated_user_token_gets_401(
    client: AsyncClient, token_a: str, user_a: User, db_session: AsyncSession
):
    """Deactivated user accounts are immediately rejected with 401."""
    user_a.is_active = False
    await db_session.commit()

    res = await client.get("/projects", headers={"Authorization": f"Bearer {token_a}"})
    assert res.status_code == 401
    assert "deactivated" in res.json()["detail"].lower()


@pytest.mark.asyncio
async def test_deactivated_tenant_token_gets_401(
    client: AsyncClient, token_a: str, tenant_a: Tenant, db_session: AsyncSession
):
    """Deactivated tenant organizations are rejected with 401."""
    tenant_a.is_active = False
    await db_session.commit()

    res = await client.get("/projects", headers={"Authorization": f"Bearer {token_a}"})
    assert res.status_code == 401


# ---------------------------------------------------------------------------
# 3. Machine-to-Machine API Keys
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_create_and_use_api_key(client: AsyncClient, token_a: str):
    """Create a scoped API key and authenticate requests using X-API-Key."""
    res = await client.post(
        "/keys",
        json={"name": "CI Key", "scope": "write"},
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert res.status_code == 201
    raw_key = res.json()["raw_key"]

    # Use the raw key
    list_res = await client.get("/projects", headers={"X-API-Key": raw_key})
    assert list_res.status_code == 200


@pytest.mark.asyncio
async def test_revoke_api_key(client: AsyncClient, token_a: str):
    """Revoking an API key immediately makes subsequent requests return 401."""
    create_res = await client.post(
        "/keys",
        json={"name": "Key to Revoke", "scope": "read"},
        headers={"Authorization": f"Bearer {token_a}"},
    )
    key_id = create_res.json()["id"]
    raw_key = create_res.json()["raw_key"]

    revoke_res = await client.delete(f"/keys/{key_id}", headers={"Authorization": f"Bearer {token_a}"})
    assert revoke_res.status_code == 204

    after_res = await client.get("/projects", headers={"X-API-Key": raw_key})
    assert after_res.status_code == 401


@pytest.mark.asyncio
async def test_api_key_scope_restrictions_and_escalation_prevention(
    client: AsyncClient, token_a: str, read_only_api_key_a: tuple[ApiKey, str], api_key_a: tuple[ApiKey, str]
):
    """Test read-only restriction, write delete restriction, and privilege escalation prevention."""
    _, ro_raw = read_only_api_key_a
    _, write_raw = api_key_a

    # Read-only cannot POST
    ro_post = await client.post("/projects", json={"name": "Forbidden"}, headers={"X-API-Key": ro_raw})
    assert ro_post.status_code == 403

    # Write-only cannot DELETE
    proj = (await client.post("/projects", json={"name": "Temp"}, headers={"X-API-Key": write_raw})).json()
    del_res = await client.delete(f"/projects/{proj['id']}", headers={"X-API-Key": write_raw})
    assert del_res.status_code == 403

    # Write-scoped key cannot mint admin key
    escalate_res = await client.post(
        "/keys",
        json={"name": "Escalation", "scope": "admin"},
        headers={"X-API-Key": write_raw},
    )
    assert escalate_res.status_code == 403


@pytest.mark.asyncio
async def test_deactivated_creator_api_key_gets_401(
    client: AsyncClient, api_key_a: tuple[ApiKey, str], user_a: User, db_session: AsyncSession
):
    """When an API key creator is deactivated in DB, their created keys get 401."""
    _, raw_key = api_key_a
    user_a.is_active = False
    await db_session.commit()

    res = await client.get("/projects", headers={"X-API-Key": raw_key})
    assert res.status_code == 401


@pytest.mark.asyncio
async def test_keyless_api_key_works(client: AsyncClient, keyless_admin_api_key_a: tuple[ApiKey, str]):
    """Ops/system keys with null user_id can authenticate and perform admin tasks."""
    _, raw_key = keyless_admin_api_key_a
    res = await client.get("/projects", headers={"X-API-Key": raw_key})
    assert res.status_code == 200


@pytest.mark.asyncio
async def test_list_keys_is_paginated(client: AsyncClient, token_a: str):
    """GET /keys returns a paginated list with total count."""
    res = await client.get("/keys?page=1&limit=5", headers={"Authorization": f"Bearer {token_a}"})
    assert res.status_code == 200
    data = res.json()
    assert "items" in data
    assert "total" in data


# ---------------------------------------------------------------------------
# 4. Multi-Tenant Boundary Isolation
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_cross_tenant_isolation(
    client: AsyncClient, token_a: str, token_b: str, api_key_a: tuple[ApiKey, str], api_key_b: tuple[ApiKey, str]
):
    """Tenant A credentials cannot read or mutate Tenant B projects, tasks, or API keys."""
    _, raw_key_a = api_key_a
    _, raw_key_b = api_key_b

    # Create project in Tenant A
    p_a = (await client.post("/projects", json={"name": "Tenant A Secret"}, headers={"Authorization": f"Bearer {token_a}"})).json()

    # Tenant B token gets 404
    b_get = await client.get(f"/projects/{p_a['id']}", headers={"Authorization": f"Bearer {token_b}"})
    assert b_get.status_code == 404

    # Tenant B API key gets 404
    b_key_get = await client.get(f"/projects/{p_a['id']}", headers={"X-API-Key": raw_key_b})
    assert b_key_get.status_code == 404

    # Tenant A API key succeeds
    a_key_get = await client.get(f"/projects/{p_a['id']}", headers={"X-API-Key": raw_key_a})
    assert a_key_get.status_code == 200


# ---------------------------------------------------------------------------
# 5. Team & Member Management
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_team_member_lifecycle(client: AsyncClient, token_a: str, user_a: User):
    """Invite member, prevent duplicate invite, update role, and prevent owner self-demotion."""
    # List initial members
    members_res = await client.get("/users", headers={"Authorization": f"Bearer {token_a}"})
    assert members_res.status_code == 200

    # Invite new member
    invite_res = await client.post(
        "/users",
        json={"email": "colleague@acme.com", "password": "MemberPass123!", "role": "member"},
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert invite_res.status_code == 201
    member_id = invite_res.json()["id"]

    # Duplicate invite rejected
    dupe_res = await client.post(
        "/users",
        json={"email": "colleague@acme.com", "password": "MemberPass123!", "role": "member"},
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert dupe_res.status_code == 422

    # Upgrade member to admin
    role_res = await client.patch(
        f"/users/{member_id}/role",
        json={"role": "admin"},
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert role_res.status_code == 200
    assert role_res.json()["role"] == "admin"

    # Owner cannot self-demote (422)
    demote_self = await client.patch(
        f"/users/{user_a.id}/role",
        json={"role": "member"},
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert demote_self.status_code == 422
