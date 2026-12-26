
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi.testclient import TestClient

from app.main import app
from app.api import conversations as conversations_api


client = TestClient(app)


def setup_function():
    # Keep each test independent.
    conversations_api.conversations.clear()
    conversations_api.opted_out_awbs.clear()


def test_create_conversation_success(monkeypatch):
    mock_service = Mock()

    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        lambda api_key: mock_service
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
    assert data["messages"][0]["text"]


def test_create_conversation_rejects_empty_awb():
    response = client.post(
        "/api/eval/conversations",
        json={
            "awb": "   ",
            "tms_api_key": "test-key"
        }
    )

    assert response.status_code == 400


def test_create_conversation_rejects_empty_api_key():
    response = client.post(
        "/api/eval/conversations",
        json={
            "awb": "TEST123",
            "tms_api_key": "   "
        }
    )

    assert response.status_code == 400


def test_send_message_success(monkeypatch):
    mock_service = Mock()

    mock_service.process_message.return_value = SimpleNamespace(
        action=conversations_api.ActionType.REDIRECT,
        response="Sure! Which delivery time slot works for you?"
    )

    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        lambda api_key: mock_service
    )

    create_response = client.post(
        "/api/eval/conversations",
        json={
            "awb": "TEST123",
            "tms_api_key": "test-key"
        }
    )

    conversation_id = create_response.json()["conversation_id"]

    response = client.post(
        f"/api/eval/conversations/{conversation_id}/messages",
        json={"text": "I want delivery tomorrow"}
    )

    assert response.status_code == 200

    assert response.json()["messages"][0]["text"] == (
        "Sure! Which delivery time slot works for you?"
    )

    mock_service.process_message.assert_called_once_with(
        awb="TEST123",
        message="I want delivery tomorrow"
    )


def test_send_message_rejects_unknown_conversation():
    response = client.post(
        "/api/eval/conversations/unknown-id/messages",
        json={"text": "Hello"}
    )

    assert response.status_code == 404


def test_send_message_rejects_empty_message(monkeypatch):
    mock_service = Mock()

    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        lambda api_key: mock_service
    )

    create_response = client.post(
        "/api/eval/conversations",
        json={
            "awb": "TEST123",
            "tms_api_key": "test-key"
        }
    )

    conversation_id = create_response.json()["conversation_id"]

    response = client.post(
        f"/api/eval/conversations/{conversation_id}/messages",
        json={"text": "   "}
    )

    assert response.status_code == 400


def test_stop_suppresses_future_messages(monkeypatch):
    mock_service = Mock()

    mock_service.process_message.return_value = SimpleNamespace(
        action=conversations_api.ActionType.OPT_OUT,
        response="You have been opted out."
    )

    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        lambda api_key: mock_service
    )

    create_response = client.post(
        "/api/eval/conversations",
        json={
            "awb": "STOP123",
            "tms_api_key": "test-key"
        }
    )

    conversation_id = create_response.json()["conversation_id"]

    stop_response = client.post(
        f"/api/eval/conversations/{conversation_id}/messages",
        json={"text": "STOP"}
    )

    assert stop_response.status_code == 200
    assert stop_response.json()["messages"] == []

    assert "STOP123" in conversations_api.opted_out_awbs

    # Further messages must not reach the conversation service.
    mock_service.process_message.reset_mock()

    later_response = client.post(
        f"/api/eval/conversations/{conversation_id}/messages",
        json={"text": "Hello again"}
    )

    assert later_response.status_code == 200
    assert later_response.json()["messages"] == []

    mock_service.process_message.assert_not_called()


def test_opted_out_awb_cannot_start_new_conversation(monkeypatch):
    conversations_api.opted_out_awbs.add("STOP123")

    mock_service = Mock()

    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        lambda api_key: mock_service
    )

    response = client.post(
        "/api/eval/conversations",
        json={
            "awb": "STOP123",
            "tms_api_key": "test-key"
        }
    )

    assert response.status_code == 403

    mock_service.process_message.assert_not_called()
