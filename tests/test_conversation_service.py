
from unittest.mock import Mock

from app.services.conversation_service import ConversationService
from app.models.agent_decision import ActionType


def create_service():
    """Create a service with a mocked TMS client."""
    mock_tms = Mock()
    service = ConversationService(mock_tms)
    return service, mock_tms



def test_service_returns_agent_decision():
    service, mock_tms = create_service()

    decision = service.process_message(
        awb="TEST123",
        message="I want delivery tomorrow"
    )

    assert decision.action == ActionType.REATTEMPT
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

    decision = service.process_message(
        "TEST123",
        "I want to pay online"
    )

    assert decision.action == ActionType.PREPAID
    mock_tms.convert_to_prepaid.assert_called_once()


def test_service_handles_customer_refusal():
    service, mock_tms = create_service()

    decision = service.process_message(
        "TEST123",
        "I don't want this order"
    )

    assert decision.action == ActionType.RTO
    mock_tms.mark_rto.assert_called_once()
