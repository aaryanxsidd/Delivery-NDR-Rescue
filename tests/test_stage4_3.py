from pathlib import Path

from fastapi.testclient import TestClient

from app.main import SPA_ROUTES, create_app


def test_spa_routes_serve_index_html_when_dist_exists(tmp_path):
    dist = tmp_path / "dist"
    assets = dist / "assets"
    assets.mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><html><body>SPA OK</body></html>", encoding="utf-8")
    (assets / "app.js").write_text("console.log('ok');", encoding="utf-8")

    client = TestClient(create_app(frontend_dist_dir=dist))

    for route in SPA_ROUTES:
        res = client.get(route)
        assert res.status_code == 200
        assert "SPA OK" in res.text

    asset_res = client.get("/assets/app.js")
    assert asset_res.status_code == 200
    assert "console.log('ok')" in asset_res.text


def test_api_docs_and_sensitive_paths_not_intercepted_by_spa(tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir(parents=True)
    (dist / "index.html").write_text("<html>SPA</html>", encoding="utf-8")

    client = TestClient(create_app(frontend_dist_dir=dist))

    # Health & API docs remain served by FastAPI
    health_body = client.get("/health").json()
    assert health_body["status"] == "healthy"
    assert set(health_body.keys()) == {"status", "database_status", "database_error"}
    assert client.get("/openapi.json").status_code == 200

    # Protected API routes still return 401, not SPA index.html
    assert client.get("/api/ops/metrics").status_code == 401
    assert client.get("/api/ops/nonexistent").status_code == 404

    # Sensitive project files must return 404
    for sensitive in ["/.env", "/app/config.py", "/data/dellivery.db", "/.git/HEAD"]:
        res = client.get(sensitive)
        assert res.status_code == 404


def test_missing_frontend_build_falls_back_cleanly(tmp_path):
    missing_dist = tmp_path / "does_not_exist"
    client = TestClient(create_app(frontend_dist_dir=missing_dist))

    root = client.get("/")
    assert root.status_code == 200
    assert root.json()["status"] == "success"
    health_body = client.get("/health").json()
    assert health_body["status"] == "healthy"
    assert set(health_body.keys()) == {"status", "database_status", "database_error"}
