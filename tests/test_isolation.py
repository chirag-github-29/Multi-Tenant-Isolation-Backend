import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


@pytest.fixture
def two_tenants():
    """Create two tenants and return their API keys."""
    resp_a = client.post("/tenants", json={"name": "TestTenantA", "tier": "free"})
    resp_b = client.post("/tenants", json={"name": "TestTenantB", "tier": "free"})

    assert resp_a.status_code == 200
    assert resp_b.status_code == 200

    return resp_a.json()["api_key"], resp_b.json()["api_key"]


def test_tenant_cannot_see_other_tenants_tasks(two_tenants):
    key_a, key_b = two_tenants

    # Tenant A creates a task
    create_resp = client.post(
        "/tasks",
        json={"title": "Tenant A secret task"},
        headers={"X-API-Key": key_a},
    )
    assert create_resp.status_code == 200

    # Tenant B lists tasks — must NOT see Tenant A's task
    list_resp_b = client.get("/tasks", headers={"X-API-Key": key_b})
    assert list_resp_b.status_code == 200
    assert list_resp_b.json() == []

    # Tenant A lists tasks — must see its own task
    list_resp_a = client.get("/tasks", headers={"X-API-Key": key_a})
    assert list_resp_a.status_code == 200
    titles = [t["title"] for t in list_resp_a.json()]
    assert "Tenant A secret task" in titles


def test_invalid_api_key_rejected():
    resp = client.get("/tasks", headers={"X-API-Key": "not-a-real-key"})
    assert resp.status_code == 401