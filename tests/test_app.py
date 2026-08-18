from fastapi.testclient import TestClient

from app.main import app


def test_unauthenticated_admin_redirects():
    response = TestClient(app).get("/admin", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/login"
