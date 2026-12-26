
import pytest
from fastapi.testclient import TestClient
from types import SimpleNamespace

from app.main import app
from app.api import conversations as conversations_api
from app.models.agent_decision import ActionType


@pytest.fixture(autouse=True)
def isolated_database(tmp_path, monkeypatch):
    # Give every test its own temporary database.
    monkeypatch.setattr(
        conversations_api.database,
        "DATABASE_PATH",
        tmp_path / "test.db"
    )

    conversations_api.database.init_db()
    conversations_api.active_services.clear()


@pytest.fixture
def client():
    return TestClient(app)


def make_fake_service(action=ActionType.REDIRECT):
    """Create a fake service with the attributes expected by the API."""

    fake_agent = SimpleNamespace(
        state="idle",
        address={
            "line1": None,
            "landmark": None,
            "city": None,
            "pincode": None
        }
    )

    def process_message(awb, message):
        return SimpleNamespace(
            action=action,
            response=(
                "You have been opted out."
                if action == ActionType.OPT_OUT
                else "Please contact our support team."
            )
        )

    return SimpleNamespace(
        agent=fake_agent,
        process_message=process_message
    )


def test_create_conversation_success(client, monkeypatch):
    service = make_fake_service()

    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        lambda api_key: service
    )

    response = client.post(
        "/api/eval/conversations",
        json={
            "awb": "TEST123",
            "tms_api_key": "test-key"
        }
    )

    assert response.status_code == 200
    data = response.json()

    assert "conversation_id" in data
    assert len(data["messages"]) == 1


def test_create_conversation_rejects_empty_awb(client):
    response = client.post(
        "/api/eval/conversations",
        json={
            "awb": " ",
            "tms_api_key": "test-key"
        }
    )

    assert response.status_code == 400


def test_create_conversation_rejects_empty_api_key(client):
    response = client.post(
        "/api/eval/conversations",
        json={
            "awb": "TEST123",
            "tms_api_key": " "
        }
    )

    assert response.status_code == 400


def test_send_message_success(client, monkeypatch):
    service = make_fake_service()

    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        lambda api_key: service
    )

    create_response = client.post(
        "/api/eval/conversations",
        json={"awb": "TEST123", "tms_api_key": "test-key"}
    )

    conversation_id = create_response.json()["conversation_id"]

    response = client.post(
        f"/api/eval/conversations/{conversation_id}/messages",
        json={"text": "Hello"}
    )

    assert response.status_code == 200
    assert response.json()["messages"][0]["text"] == (
        "Please contact our support team."
    )

    conversation = conversations_api.database.get_conversation(
        conversation_id
    )

    assert conversation["agent_state"] == "idle"


def test_send_message_rejects_unknown_conversation(client):
    response = client.post(
        "/api/eval/conversations/unknown-id/messages",
        json={"text": "Hello"}
    )

    assert response.status_code == 404


def test_send_message_rejects_empty_message(client, monkeypatch):
    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        lambda api_key: make_fake_service()
    )

    create_response = client.post(
        "/api/eval/conversations",
        json={"awb": "TEST123", "tms_api_key": "test-key"}
    )

    conversation_id = create_response.json()["conversation_id"]

    response = client.post(
        f"/api/eval/conversations/{conversation_id}/messages",
        json={"text": " "}
    )

    assert response.status_code == 400


def test_stop_suppresses_future_messages(client, monkeypatch):
    service = make_fake_service(ActionType.OPT_OUT)

    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        lambda api_key: service
    )

    create_response = client.post(
        "/api/eval/conversations",
        json={"awb": "TEST123", "tms_api_key": "test-key"}
    )

    conversation_id = create_response.json()["conversation_id"]

    stop_response = client.post(
        f"/api/eval/conversations/{conversation_id}/messages",
        json={"text": "STOP"}
    )

    assert stop_response.status_code == 200
    assert stop_response.json()["messages"] == []
    assert conversations_api.database.is_opted_out("TEST123")

    future_response = client.post(
        f"/api/eval/conversations/{conversation_id}/messages",
        json={"text": "Please reschedule"}
    )

    assert future_response.status_code == 200
    assert future_response.json()["messages"] == []


def test_opted_out_awb_cannot_start_new_conversation(client):
    conversations_api.database.add_opt_out("TEST123")

    response = client.post(
        "/api/eval/conversations",
        json={"awb": "TEST123", "tms_api_key": "test-key"}
    )

    assert response.status_code == 403


def test_conversation_recovers_after_restart(client, monkeypatch):
    default_address = {
        "line1": None,
        "landmark": None,
        "city": None,
        "pincode": None
    }

    def make_service(api_key):
        agent = SimpleNamespace(
            state="idle",
            address=default_address.copy()
        )

        def process_message(awb, message):
            # Confirm that the previous state was restored.
            assert agent.state == "collect_address"
            assert agent.address["line1"] == "Flat 302"
            assert agent.address["pincode"] == "751001"

            return SimpleNamespace(
                action=ActionType.REDIRECT,
                response="Your address details have been restored."
            )

        return SimpleNamespace(
            agent=agent,
            process_message=process_message
        )

    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        make_service
    )

    # Configure a key for recovery after restart.
    monkeypatch.setattr(
        conversations_api.settings,
        "TMS_API_KEY",
        "test-recovery-key"
    )

    # Create the original conversation.
    create_response = client.post(
        "/api/eval/conversations",
        json={
            "awb": "TEST123",
            "tms_api_key": "test-original-key"
        }
    )

    assert create_response.status_code == 200

    conversation_id = create_response.json()["conversation_id"]

    # Simulate the agent collecting an address before restart.
    saved_address = {
        "line1": "Flat 302",
        "landmark": "Near City Mall",
        "city": "Bhubaneswar",
        "pincode": "751001"
    }

    conversations_api.database.update_agent_state(
        conversation_id=conversation_id,
        agent_state="collect_address",
        agent_address=saved_address
    )

    # Simulate a server restart by clearing in-memory services.
    conversations_api.active_services.clear()

    # Send a message without an API key, as the evaluator does.
    response = client.post(
        f"/api/eval/conversations/{conversation_id}/messages",
        json={"text": "Here are my details"}
    )

    assert response.status_code == 200

    assert response.json()["messages"][0]["text"] == (
        "Your address details have been restored."
    )

    # Confirm the service was recreated.
    assert conversation_id in conversations_api.active_services


def test_human_takeover_suppresses_ai_responses(client, monkeypatch):
    """Customer messages should be saved without invoking the AI."""

    calls = {"count": 0}

    def process_message(awb, message):
        calls["count"] += 1
        return SimpleNamespace(
            action=ActionType.REDIRECT,
            response="AI response"
        )

    service = make_fake_service()
    service.process_message = process_message

    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        lambda api_key: service
    )

    # Create a conversation.
    create_response = client.post(
        "/api/eval/conversations",
        json={"awb": "TEST123", "tms_api_key": "test-key"}
    )

    conversation_id = create_response.json()["conversation_id"]

    # Enable human takeover.
    takeover_response = client.post(
        f"/api/ops/conversations/{conversation_id}/takeover"
    )

    assert takeover_response.status_code == 200
    assert takeover_response.json()["human_takeover"] is True

    # Send a customer message.
    message_response = client.post(
        f"/api/eval/conversations/{conversation_id}/messages",
        json={"text": "Where is my order?"}
    )

    assert message_response.status_code == 200
    assert message_response.json()["messages"] == []
    assert message_response.json()["human_takeover"] is True

    # AI must not have processed the message.
    assert calls["count"] == 0

    # Customer message must still be saved.
    messages = conversations_api.database.get_messages(
        conversation_id
    )

    assert messages[-1]["sender"] == "customer"
    assert messages[-1]["message_text"] == "Where is my order?"


def test_releasing_takeover_restores_ai_responses(client, monkeypatch):
    """After release, the automated agent should process messages."""

    calls = {"count": 0}

    def process_message(awb, message):
        calls["count"] += 1
        return SimpleNamespace(
            action=ActionType.REDIRECT,
            response="AI response restored"
        )

    service = make_fake_service()
    service.process_message = process_message

    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        lambda api_key: service
    )

    # Create a conversation.
    create_response = client.post(
        "/api/eval/conversations",
        json={"awb": "TEST456", "tms_api_key": "test-key"}
    )

    conversation_id = create_response.json()["conversation_id"]

    # Enable takeover.
    takeover_response = client.post(
        f"/api/ops/conversations/{conversation_id}/takeover"
    )

    assert takeover_response.status_code == 200

    # Release takeover.
    release_response = client.post(
        f"/api/ops/conversations/{conversation_id}/release"
    )

    assert release_response.status_code == 200
    assert release_response.json()["human_takeover"] is False

    # Send a new message.
    message_response = client.post(
        f"/api/eval/conversations/{conversation_id}/messages",
        json={"text": "Please help me"}
    )

    assert message_response.status_code == 200
    assert message_response.json()["messages"][0]["text"] == (
        "AI response restored"
    )

    assert calls["count"] == 1
