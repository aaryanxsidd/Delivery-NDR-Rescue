import pytest
from fastapi.testclient import TestClient

from app import database
from app.config import settings
from app.main import app, create_app
from tests.conftest import authenticate_client


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "customer_chat.db")
    database.init_db()


def test_customer_chat_requires_valid_token_and_masks_awb():
    client = TestClient(app)
    assert client.get("/api/chat/session").status_code == 401
    assert client.get("/api/chat/session?token=bad.token").status_code == 401
    assert client.post("/api/chat/messages", json={"text": "hi"}).status_code == 401

    # Operator generates a scoped chat link
    ops_client = authenticate_client(TestClient(app))
    database.create_conversation("cid-cust-1", "AWB987654321", brand="Wakefit")
    database.save_message("cid-cust-1", "assistant", "Hello! Please confirm your slot.")

    link_res = ops_client.post("/api/ops/conversations/cid-cust-1/chat-link")
    assert link_res.status_code == 200
    token = link_res.json()["token"]
    assert link_res.json()["chat_path"] == f"/chat?token={token}"

    # Customer accesses only their own conversation with masked AWB
    res = client.get(f"/api/chat/session?token={token}")
    assert res.status_code == 200
    body = res.json()
    assert body["conversation_id"] == "cid-cust-1"
    assert body["awb_masked"] == "********4321"
    assert "AWB987654321" not in str(body)
    assert body["brand_display_name"] == "Wakefit"
    assert len(body["messages"]) == 1


def test_customer_chat_demo_mode_gating_messaging_and_stop(monkeypatch):
    client = TestClient(app)

    # Disabled by default
    monkeypatch.setattr(settings, "ENABLE_DEMO_CHAT", False)
    assert client.get("/api/chat/demo/status").json() == {"demo_enabled": False}
    assert client.post("/api/chat/demo/start", json={}).status_code == 404

    # Enabled for local demo
    monkeypatch.setattr(settings, "ENABLE_DEMO_CHAT", True)
    assert client.get("/api/chat/demo/status").json() == {"demo_enabled": True}

    start_res = client.post(
        "/api/chat/demo/start",
        json={
            "reason_code": "FUTURE_DELIVERY_REQUESTED",
            "language": "hinglish",
            "brand": "Wakefit",
        },
    )
    assert start_res.status_code == 200
    data = start_res.json()
    token = data["token"]
    assert data["language"] == "hinglish"
    assert "future delivery date" in data["messages"][0]["text"].lower()

    # Customer sends STOP -> conversation closes and further messages are rejected
    stop_res = client.post(
        "/api/chat/messages",
        headers={"Authorization": f"Bearer {token}"},
        json={"text": "STOP"},
    )
    assert stop_res.status_code == 200
    stop_body = stop_res.json()
    assert stop_body["opted_out"] is True
    assert stop_body["resolution_status"] == "resolved"

    after_stop = client.post(
        "/api/chat/messages",
        headers={"Authorization": f"Bearer {token}"},
        json={"text": "Hello again"},
    )
    assert after_stop.status_code == 403


def test_customer_chat_spa_route_served_when_dist_exists(tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html><body>NDR App</body></html>", encoding="utf-8")
    test_app = create_app(frontend_dist_dir=dist)
    client = TestClient(test_app)
    res = client.get("/chat")
    assert res.status_code == 200
    assert "NDR App" in res.text
