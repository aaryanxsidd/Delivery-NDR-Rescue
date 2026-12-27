
from datetime import date
from unittest.mock import Mock, patch

from app import database
from app.services.conversation_service import ConversationService
from app.models.agent_decision import ActionType, AgentDecision


def create_service(conversation_id=None):
    """Create a service with a mocked TMS client."""
    mock_tms = Mock()

    service = ConversationService(
        mock_tms,
        conversation_id=conversation_id
    )

    return service, mock_tms


def setup_test_conversation(tmp_path, monkeypatch, conversation_id, awb):
    """Create an isolated database and test conversation."""

    monkeypatch.setattr(
        database,
        "DATABASE_PATH",
        tmp_path / "test.db"
    )

    database.init_db()

    database.create_conversation(
        conversation_id=conversation_id,
        awb=awb
    )


def test_service_returns_agent_decision():
    service, mock_tms = create_service()

    # Monday, 28 December 2026.
    # Tomorrow is Tuesday, a valid delivery day.
    service.agent.today = lambda: date(2026, 12, 28)

    decision = service.process_message(
        awb="TEST123",
        message="I want delivery tomorrow"
    )

    assert decision.action == ActionType.REATTEMPT
    assert decision.date == "2026-12-29"
    assert decision.slot is None

    mock_tms.reattempt_shipment.assert_not_called()


def test_service_checks_pincode_serviceability():
    service, mock_tms = create_service()

    mock_tms.check_pincode_serviceability.return_value = {
        "serviceable": True
    }

    service.process_message("TEST123", "My address is wrong")

    decision = service.process_message(
        "TEST123",
        "Flat 302, Shanti Apartments, near SBI ATM, 411021"
    )

    assert decision.action == ActionType.REDIRECT
    mock_tms.check_pincode_serviceability.assert_called_once_with("411021")


def test_service_does_not_update_unserviceable_address():
    service, mock_tms = create_service()

    mock_tms.check_pincode_serviceability.return_value = {
        "serviceable": False
    }

    service.process_message("TEST123", "My address is wrong")

    service.process_message(
        "TEST123",
        "Flat 302, Shanti Apartments, near SBI ATM, 411021"
    )

    mock_tms.update_address.assert_not_called()


def test_service_updates_address_after_confirmation():
    service, mock_tms = create_service()

    mock_tms.check_pincode_serviceability.return_value = {
        "serviceable": True
    }

    service.process_message("TEST123", "My address is wrong")

    service.process_message(
        "TEST123",
        "Flat 302, Shanti Apartments, near SBI ATM, 411021"
    )

    decision = service.process_message("TEST123", "Yes, correct")

    assert decision.action == ActionType.ADDRESS_UPDATE
    mock_tms.update_address.assert_called_once()


def test_service_handles_stop_request():
    service, mock_tms = create_service()

    decision = service.process_message("TEST123", "STOP")

    assert decision.action == ActionType.OPT_OUT
    mock_tms.opt_out_customer.assert_called_once()


def test_service_handles_prepaid_request():
    service, mock_tms = create_service()

    # First message: customer requests online payment.
    decision = service.process_message(
        "TEST123",
        "I want to pay online"
    )

    # Agent must ask for confirmation first.
    assert decision.action == ActionType.REDIRECT
    assert service.agent.state == "confirm_prepaid"

    # TMS must not be called before confirmation.
    mock_tms.convert_to_prepaid.assert_not_called()

    # Second message: customer confirms.
    decision = service.process_message(
        "TEST123",
        "Yes"
    )

    assert decision.action == ActionType.PREPAID

    mock_tms.convert_to_prepaid.assert_called_once_with(
        awb="TEST123",
        idempotency_key="prepaid-TEST123"
    )


def test_service_handles_customer_refusal():
    service, mock_tms = create_service()

    decision = service.process_message(
        "TEST123",
        "I don't want this order"
    )

    assert decision.action == ActionType.RTO
    mock_tms.mark_rto.assert_called_once()


def test_service_handles_address_update_failure():
    service, mock_tms = create_service()

    mock_tms.check_pincode_serviceability.return_value = {
        "serviceable": True
    }

    mock_tms.update_address.side_effect = Exception("TMS unavailable")

    service.process_message("TEST123", "My address is wrong")

    service.process_message(
        "TEST123",
        "Flat 302, Shanti Apartments, near SBI ATM, 411021"
    )

    decision = service.process_message("TEST123", "Yes, correct")

    assert decision.action == ActionType.ADDRESS_UPDATE
    assert "couldn't update" in decision.response.lower()
    mock_tms.update_address.assert_called_once()


def test_service_handles_prepaid_failure():
    service, mock_tms = create_service()

    mock_tms.convert_to_prepaid.side_effect = Exception(
        "TMS unavailable"
    )

    # First message: request payment conversion.
    decision = service.process_message(
        "TEST123",
        "I want to pay online"
    )

    assert decision.action == ActionType.REDIRECT
    mock_tms.convert_to_prepaid.assert_not_called()

    # Second message: confirm payment conversion.
    decision = service.process_message(
        "TEST123",
        "Yes"
    )

    assert decision.action == ActionType.PREPAID
    assert "couldn't process" in decision.response.lower()
    mock_tms.convert_to_prepaid.assert_called_once()


def test_service_handles_reattempt_failure():
    service, mock_tms = create_service()

    mock_tms.reattempt_shipment.side_effect = Exception(
        "TMS unavailable"
    )

    decision_from_agent = AgentDecision(
        action=ActionType.REATTEMPT,
        response="Please confirm your delivery.",
        language="English",
        date="2026-12-29",
        slot="morning"
    )

    with patch.object(
        service.agent,
        "process_message",
        return_value=decision_from_agent
    ):

        decision = service.process_message(
            "TEST123",
            "Please schedule my delivery"
        )

        assert decision.action == ActionType.REATTEMPT
        assert "confirm" in decision.response.lower()

        mock_tms.reattempt_shipment.assert_not_called()

        decision = service.process_message(
            "TEST123",
            "YES"
        )

    assert "couldn't schedule" in decision.response.lower()
    mock_tms.reattempt_shipment.assert_called_once()


def test_service_handles_pincode_check_failure():
    service, mock_tms = create_service()

    mock_tms.check_pincode_serviceability.side_effect = Exception(
        "TMS unavailable"
    )

    service.process_message("TEST123", "My address is wrong")

    decision = service.process_message(
        "TEST123",
        "Flat 302, Shanti Apartments, near SBI ATM, 411021"
    )

    assert decision.action == ActionType.CHECK_SERVICEABILITY
    assert "unable to verify" in decision.response.lower()
    mock_tms.update_address.assert_not_called()


def test_service_handles_opt_out_failure():
    service, mock_tms = create_service()

    mock_tms.opt_out_customer.side_effect = Exception(
        "TMS unavailable"
    )

    decision = service.process_message("TEST123", "STOP")

    assert decision.action == ActionType.OPT_OUT
    assert "couldn't complete" in decision.response.lower()
    mock_tms.opt_out_customer.assert_called_once()


def test_failed_address_update_can_be_retried():
    service, mock_tms = create_service()

    mock_tms.check_pincode_serviceability.return_value = {
        "serviceable": True
    }

    mock_tms.update_address.side_effect = [
        Exception("TMS unavailable"),
        {"status": "success"}
    ]

    service.process_message("TEST123", "My address is wrong")

    service.process_message(
        "TEST123",
        "Flat 302, Shanti Apartments, near SBI ATM, 411021"
    )

    first_decision = service.process_message(
        "TEST123", "Yes, correct"
    )

    assert "couldn't update" in first_decision.response.lower()

    second_decision = service.process_message(
        "TEST123", "Yes, correct"
    )

    assert mock_tms.update_address.call_count == 2
    assert second_decision.action == ActionType.ADDRESS_UPDATE

    first_key = mock_tms.update_address.call_args_list[0].kwargs[
        "idempotency_key"
    ]

    second_key = mock_tms.update_address.call_args_list[1].kwargs[
        "idempotency_key"
    ]

    assert first_key == second_key


def test_different_addresses_get_different_idempotency_keys():
    service, mock_tms = create_service()

    mock_tms.check_pincode_serviceability.return_value = {
        "serviceable": True
    }

    service.process_message("TEST123", "My address is wrong")

    service.process_message(
        "TEST123",
        "Flat 302, Shanti Apartments, near SBI ATM, 411021"
    )

    service.process_message("TEST123", "Yes, correct")

    service.process_message("TEST123", "My address is wrong")

    service.process_message(
        "TEST123",
        "Flat 404, Green Apartments, near City Mall, 751001"
    )

    service.process_message("TEST123", "Yes, correct")

    assert mock_tms.update_address.call_count == 2

    first_key = mock_tms.update_address.call_args_list[0].kwargs[
        "idempotency_key"
    ]

    second_key = mock_tms.update_address.call_args_list[1].kwargs[
        "idempotency_key"
    ]

    assert first_key != second_key


# --------------------------------------------------
# NEW TESTS: PERSISTENT REATTEMPT RECOVERY
# --------------------------------------------------


def test_pending_reattempt_survives_service_restart(
    tmp_path,
    monkeypatch
):
    conversation_id = "restart-test-001"
    awb = "AWB123456"

    setup_test_conversation(
        tmp_path,
        monkeypatch,
        conversation_id,
        awb
    )

    # First service instance.
    service1, mock_tms1 = create_service(conversation_id)

    decision_from_agent = AgentDecision(
        action=ActionType.REATTEMPT,
        response="Please confirm your delivery.",
        language="English",
        date="2026-12-29",
        slot="morning"
    )

    with patch.object(
        service1.agent,
        "process_message",
        return_value=decision_from_agent
    ):
        decision = service1.process_message(
            awb,
            "Schedule delivery"
        )

    assert "confirm" in decision.response.lower()

    # TMS must not be called before confirmation.
    mock_tms1.reattempt_shipment.assert_not_called()

    # Simulate restart by creating a completely new service.
    service2, mock_tms2 = create_service(conversation_id)

    assert service2.pending_reattempt is not None
    assert service2.pending_reattempt["awb"] == awb
    assert service2.pending_reattempt["date"] == "2026-12-29"
    assert service2.pending_reattempt["slot"] == "morning"

    # Customer confirms after restart.
    decision = service2.process_message(awb, "YES")

    assert decision.action == ActionType.REATTEMPT

    mock_tms2.reattempt_shipment.assert_called_once_with(
        awb=awb,
        date="2026-12-29",
        slot="morning",
        note="Customer confirmed delivery reattempt",
        idempotency_key="reattempt-AWB123456-2026-12-29-morning"
    )

    # Pending request must be removed after successful scheduling.
    assert database.get_pending_reattempt(conversation_id) is None


def test_pending_reattempt_rejects_different_awb(
    tmp_path,
    monkeypatch
):
    conversation_id = "restart-test-002"
    awb = "AWB123456"

    setup_test_conversation(
        tmp_path,
        monkeypatch,
        conversation_id,
        awb
    )

    service1, mock_tms1 = create_service(conversation_id)

    decision_from_agent = AgentDecision(
        action=ActionType.REATTEMPT,
        response="Please confirm your delivery.",
        language="English",
        date="2026-12-29",
        slot="evening"
    )

    with patch.object(
        service1.agent,
        "process_message",
        return_value=decision_from_agent
    ):
        service1.process_message(
            awb,
            "Schedule delivery"
        )

    # Restore the pending request in a new service.
    service2, mock_tms2 = create_service(conversation_id)

    # Try confirming it against a different shipment.
    decision = service2.process_message(
        "DIFFERENT-AWB",
        "YES"
    )

    assert decision.action == ActionType.REDIRECT
    mock_tms2.reattempt_shipment.assert_not_called()

    # The original pending request should remain intact.
    pending = database.get_pending_reattempt(conversation_id)

    assert pending is not None
    assert pending["awb"] == awb


def test_failed_reattempt_survives_restart_and_can_be_retried(
    tmp_path,
    monkeypatch
):
    conversation_id = "restart-test-003"
    awb = "AWB789456"

    setup_test_conversation(
        tmp_path,
        monkeypatch,
        conversation_id,
        awb
    )

    service1, mock_tms1 = create_service(conversation_id)

    decision_from_agent = AgentDecision(
        action=ActionType.REATTEMPT,
        response="Please confirm your delivery.",
        language="English",
        date="2026-12-29",
        slot="afternoon"
    )

    with patch.object(
        service1.agent,
        "process_message",
        return_value=decision_from_agent
    ):
        service1.process_message(
            awb,
            "Schedule delivery"
        )

    # Simulate restart.
    service2, mock_tms2 = create_service(conversation_id)

    # First TMS attempt fails.
    mock_tms2.reattempt_shipment.side_effect = Exception(
        "TMS unavailable"
    )

    failed_decision = service2.process_message(
        awb,
        "YES"
    )

    assert "couldn't schedule" in failed_decision.response.lower()

    # Failed operation must not delete the pending request.
    pending = database.get_pending_reattempt(conversation_id)

    assert pending is not None
    assert pending["awb"] == awb
    assert pending["reattempt_date"] == "2026-12-29"
    assert pending["reattempt_slot"] == "afternoon"

    # Simulate another restart.
    service3, mock_tms3 = create_service(conversation_id)

    # Second TMS attempt succeeds.
    mock_tms3.reattempt_shipment.return_value = {
        "status": "success"
    }

    successful_decision = service3.process_message(
        awb,
        "YES"
    )

    assert successful_decision.action == ActionType.REATTEMPT
    assert "scheduled" in successful_decision.response.lower()

    mock_tms3.reattempt_shipment.assert_called_once()

    # Successful operation clears the persisted request.
    assert database.get_pending_reattempt(conversation_id) is None


def test_service_populates_city_from_pincode_lookup(tmp_path, monkeypatch):
    conversation_id = "city-lookup-001"
    awb = "AWBCITY01"
    setup_test_conversation(tmp_path, monkeypatch, conversation_id, awb)

    service, mock_tms = create_service(conversation_id)
    mock_tms.check_pincode_serviceability.return_value = {
        "serviceable": True,
        "city": "Pune"
    }

    service.process_message(awb, "My address is wrong")
    check_decision = service.process_message(
        awb,
        "Flat 101, Baner Road, near SBI ATM, 411045"
    )
    assert check_decision.city == "Pune"

    confirm_decision = service.process_message(awb, "Yes, correct")
    assert confirm_decision.action == ActionType.ADDRESS_UPDATE
    mock_tms.update_address.assert_called_once_with(
        awb=awb,
        line1="Flat 101, Baner Road",
        landmark="near SBI ATM",
        city="Pune",
        pincode="411045",
        idempotency_key=service._address_idempotency_key(awb, confirm_decision),
    )


def test_service_localizes_reattempt_confirmation_and_schedule(tmp_path, monkeypatch):
    conversation_id = "loc-reattempt-001"
    awb = "AWBLOC01"
    setup_test_conversation(tmp_path, monkeypatch, conversation_id, awb)

    service, mock_tms = create_service(conversation_id)
    service.agent.today = lambda: __import__("datetime").date(2026, 12, 28)

    prompt = service.process_message(awb, "कल सुबह डिलीवरी कर दीजिए")
    assert prompt.action == ActionType.REATTEMPT
    assert prompt.language == "hi"
    assert "सुबह" in prompt.response
    assert "YES" in prompt.response

    scheduled = service.process_message(awb, "हाँ")
    assert scheduled.action == ActionType.REATTEMPT
    assert scheduled.language == "hi"
    assert "शेड्यूल" in scheduled.response
    mock_tms.reattempt_shipment.assert_called_once()
