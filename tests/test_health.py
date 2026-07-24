from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_check_reports_ok_when_dependencies_are_up():
    """Under normal test conditions, MySQL and Redis are both reachable
    (same containers the rest of the test suite depends on), so /health
    should report everything as ok."""
    resp = client.get("/health")
    assert resp.status_code == 200

    body = resp.json()
    assert body["status"] == "ok"
    assert body["mysql"] == "ok"
    assert body["redis"] == "ok"