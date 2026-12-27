
import pytest
from fastapi.testclient import TestClient
from types import SimpleNamespace

from app.main import app
from app.api import conversations as conversations_api
from app.models.agent_decision import ActionType
from tests.conftest import authenticate_client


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
    return authenticate_client(TestClient(app))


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


def test_stop_persists_closing_message_and_resolved_status(client, monkeypatch):
    service = make_fake_service(ActionType.OPT_OUT)

    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        lambda api_key: service
    )

    create_response = client.post(
        "/api/eval/conversations",
        json={"awb": "STOP999", "tms_api_key": "test-key"}
    )
    conversation_id = create_response.json()["conversation_id"]

    stop_response = client.post(
        f"/api/eval/conversations/{conversation_id}/messages",
        json={"text": "STOP"}
    )

    assert stop_response.status_code == 200
    assert stop_response.json()["messages"] == []

    convo = conversations_api.database.get_conversation(conversation_id)
    assert convo["resolution_status"] == "resolved"
    assert convo["resolved_at"] is not None

    messages = conversations_api.database.get_messages(conversation_id)
    assert messages[-1]["sender"] == "assistant"
    assert messages[-1]["message_text"] == "You have been opted out."


def test_auto_resolution_status_on_terminal_and_escalated_outcomes(client, monkeypatch):
    for action, reason, expected_status in [
        (ActionType.RTO, "Customer refused", "resolved"),
        (ActionType.PREPAID, None, "resolved"),
        (ActionType.ADDRESS_UPDATE, None, "resolved"),
        (ActionType.CLOSE_POLITELY, None, "resolved"),
        (ActionType.REDIRECT, "Pincode is not serviceable", "awaiting_action"),
    ]:
        fake_agent = SimpleNamespace(
            state="idle",
            language="en",
            reattempt_date=None,
            reattempt_slot=None,
            address={"line1": None, "landmark": None, "city": None, "pincode": None},
        )
        service = SimpleNamespace(
            agent=fake_agent,
            pending_reattempt=None,
            process_message=lambda awb, message, a=action, r=reason: SimpleNamespace(
                action=a,
                response="Done.",
                reason=r,
                date=None,
                slot=None,
            ),
        )
        monkeypatch.setattr(
            conversations_api,
            "create_conversation_service",
            lambda api_key, s=service: s
        )

        create_res = client.post(
            "/api/eval/conversations",
            json={"awb": f"AWB-{action.value}", "tms_api_key": "test-key"}
        )
        cid = create_res.json()["conversation_id"]

        msg_res = client.post(
            f"/api/eval/conversations/{cid}/messages",
            json={"text": "update"}
        )
        assert msg_res.status_code == 200
        convo = conversations_api.database.get_conversation(cid)
        assert convo["resolution_status"] == expected_status


def test_session_restores_language_and_reattempt_draft_after_restart(client, monkeypatch):
    monkeypatch.setattr(
        conversations_api.settings,
        "TMS_API_KEY",
        "test-recovery-key"
    )

    def make_service(api_key):
        agent = SimpleNamespace(
            state="idle",
            language="en",
            reattempt_date=None,
            reattempt_slot=None,
            address={"line1": None, "landmark": None, "city": None, "pincode": None},
        )

        def process_message(awb, message):
            assert agent.state == "collect_reattempt"
            assert agent.language == "hi"
            assert str(agent.reattempt_date) == "2026-12-29"
            assert agent.reattempt_slot == "morning"
            return SimpleNamespace(
                action=ActionType.REATTEMPT,
                response="Restored.",
                date="2026-12-29",
                slot="morning",
            )

        return SimpleNamespace(
            agent=agent,
            pending_reattempt=None,
            process_message=process_message,
        )

    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        make_service
    )

    create_res = client.post(
        "/api/eval/conversations",
        json={"awb": "RESTORE1", "tms_api_key": "test-key"}
    )
    cid = create_res.json()["conversation_id"]

    conversations_api.database.update_agent_state(
        conversation_id=cid,
        agent_state="collect_reattempt",
        agent_address={"line1": None, "landmark": None, "city": None, "pincode": None},
        language="hi",
        reattempt_date="2026-12-29",
        reattempt_slot="morning",
    )
    conversations_api.active_services.clear()

    res = client.post(
        f"/api/eval/conversations/{cid}/messages",
        json={"text": "हाँ"}
    )
    assert res.status_code == 200
    assert res.json()["messages"][0]["text"] == "Restored."


def test_failed_address_update_does_not_mark_resolved(client, monkeypatch):
    from unittest.mock import MagicMock
    from app.services.conversation_service import ConversationService

    mock_tms = MagicMock()
    mock_tms.check_pincode_serviceability.return_value = {"serviceable": True}
    mock_tms.update_address.side_effect = Exception("TMS 500")

    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        lambda api_key: ConversationService(mock_tms)
    )

    cid = client.post(
        "/api/eval/conversations",
        json={"awb": "FAIL-ADDR", "tms_api_key": "test-key"}
    ).json()["conversation_id"]

    client.post(
        f"/api/eval/conversations/{cid}/messages",
        json={"text": "My address is wrong. Flat 12, MG Road, near Metro, 560001"}
    )
    res = client.post(
        f"/api/eval/conversations/{cid}/messages",
        json={"text": "Yes, correct"}
    )

    assert res.status_code == 200
    reply = res.json()["messages"][0]["text"]
    assert "couldn't update" in reply.lower()
    assert "ready for updating" not in reply.lower()

    convo = conversations_api.database.get_conversation(cid)
    assert convo["resolution_status"] == "awaiting_action"
    assert convo["resolved_at"] is None
    assert convo["agent_state"] == "confirm_address"


def test_failed_prepaid_conversion_does_not_mark_resolved(client, monkeypatch):
    from unittest.mock import MagicMock
    from app.services.conversation_service import ConversationService

    mock_tms = MagicMock()
    mock_tms.convert_to_prepaid.side_effect = Exception("TMS 500")

    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        lambda api_key: ConversationService(mock_tms)
    )

    cid = client.post(
        "/api/eval/conversations",
        json={"awb": "FAIL-PREPAID", "tms_api_key": "test-key"}
    ).json()["conversation_id"]

    client.post(
        f"/api/eval/conversations/{cid}/messages",
        json={"text": "I want to pay online"}
    )
    res = client.post(
        f"/api/eval/conversations/{cid}/messages",
        json={"text": "Yes"}
    )

    assert res.status_code == 200
    reply = res.json()["messages"][0]["text"]
    assert "couldn't process" in reply.lower()
    assert "help you switch" not in reply.lower()

    convo = conversations_api.database.get_conversation(cid)
    assert convo["resolution_status"] == "awaiting_action"
    assert convo["resolved_at"] is None
    assert convo["agent_state"] == "confirm_prepaid"


def test_failed_rto_does_not_mark_resolved(client, monkeypatch):
    from unittest.mock import MagicMock
    from app.services.conversation_service import ConversationService

    mock_tms = MagicMock()
    mock_tms.mark_rto.side_effect = Exception("TMS 500")

    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        lambda api_key: ConversationService(mock_tms)
    )

    cid = client.post(
        "/api/eval/conversations",
        json={"awb": "FAIL-RTO", "tms_api_key": "test-key"}
    ).json()["conversation_id"]

    res = client.post(
        f"/api/eval/conversations/{cid}/messages",
        json={"text": "Please cancel my order"}
    )

    assert res.status_code == 200
    reply = res.json()["messages"][0]["text"]
    assert "couldn't complete" in reply.lower()
    assert "update the delivery status" not in reply.lower()

    convo = conversations_api.database.get_conversation(cid)
    assert convo["resolution_status"] == "awaiting_action"
    assert convo["resolved_at"] is None


def test_failed_reattempt_does_not_mark_resolved(client, monkeypatch):
    from datetime import date
    from unittest.mock import MagicMock
    from app.services.conversation_service import ConversationService

    mock_tms = MagicMock()
    mock_tms.reattempt_shipment.side_effect = Exception("TMS 500")

    def make_svc(api_key):
        svc = ConversationService(mock_tms)
        svc.agent.today = lambda: date(2026, 12, 28)
        return svc

    monkeypatch.setattr(
        conversations_api,
        "create_conversation_service",
        make_svc
    )

    cid = client.post(
        "/api/eval/conversations",
        json={"awb": "FAIL-REATTEMPT", "tms_api_key": "test-key"}
    ).json()["conversation_id"]

    client.post(
        f"/api/eval/conversations/{cid}/messages",
        json={"text": "Tomorrow morning"}
    )
    res = client.post(
        f"/api/eval/conversations/{cid}/messages",
        json={"text": "YES"}
    )

    assert res.status_code == 200
    reply = res.json()["messages"][0]["text"]
    assert "couldn't schedule" in reply.lower()
    assert "has been scheduled" not in reply.lower()

    convo = conversations_api.database.get_conversation(cid)
    assert convo["resolution_status"] == "awaiting_action"
    assert convo["resolved_at"] is None
    assert conversations_api.database.get_pending_reattempt(cid) is not None


def test_opening_greetings_cover_all_five_ndr_reasons_and_languages():
    reasons = [
        "CUSTOMER_NOT_REACHABLE",
        "ADDRESS_ISSUE",
        "FUTURE_DELIVERY_REQUESTED",
        "CUSTOMER_REFUSED",
        "COD_NOT_READY",
    ]
    for reason in reasons:
        assert reason in conversations_api.OPENING_GREETINGS
        for lang in ("en", "hi", "hinglish", "ta"):
            text, detected = conversations_api._build_opening_greeting(
                shipment={"awb": "AWB-G"},
                ndr_record={"reason_code": reason, "preferred_language": lang},
            )
            assert detected == lang
            assert isinstance(text, str) and len(text) > 15

