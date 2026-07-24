from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_create_tenant_returns_api_key():
    resp = client.post("/tenants", json={"name": "ProvisionTestTenant", "tier": "free"})
    assert resp.status_code == 200

    body = resp.json()
    assert body["name"] == "ProvisionTestTenant"
    assert body["tier"] == "free"
    assert "id" in body
    assert "api_key" in body
    assert len(body["api_key"]) > 10  # sanity check it's a real generated key


def test_create_tenant_defaults_to_free_tier():
    resp = client.post("/tenants", json={"name": "DefaultTierTenant"})
    assert resp.status_code == 200
    assert resp.json()["tier"] == "free"


def test_create_tenant_rejects_invalid_tier():
    resp = client.post("/tenants", json={"name": "BadTierTenant", "tier": "enterprise"})
    assert resp.status_code == 400


def test_each_tenant_gets_unique_api_key():
    resp_a = client.post("/tenants", json={"name": "UniqueKeyTenantA"})
    resp_b = client.post("/tenants", json={"name": "UniqueKeyTenantB"})

    key_a = resp_a.json()["api_key"]
    key_b = resp_b.json()["api_key"]

    assert key_a != key_b