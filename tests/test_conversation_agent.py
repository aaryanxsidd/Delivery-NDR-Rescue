
from app.agents.conversation_agent import ConversationAgent
from app.models.agent_decision import ActionType



def test_detects_delivery_reattempt():
    agent = ConversationAgent()

    result = agent.process_message("I want delivery tomorrow")

    assert result.action == ActionType.REATTEMPT



def test_detects_customer_refusal():
    agent = ConversationAgent()

    result = agent.process_message("I don't want this order")

    assert result.action == ActionType.RTO


def test_detects_prepaid_request():
    agent = ConversationAgent()

    result = agent.process_message("I want to pay online")

    assert result.action == ActionType.PREPAID


def test_detects_stop_request():
    agent = ConversationAgent()

    result = agent.process_message("STOP")

    assert result.action == ActionType.OPT_OUT


def test_unknown_message_redirects():
    agent = ConversationAgent()

    result = agent.process_message("What is the weather today?")

    assert result.action == ActionType.REDIRECT


def test_detects_hinglish_reattempt():
    agent = ConversationAgent()

    result = agent.process_message("Kal deliver kar dena", "hinglish")

    assert result.action == ActionType.REATTEMPT


def test_detects_hindi_refusal():
    agent = ConversationAgent()

    result = agent.process_message("मुझे यह ऑर्डर नहीं चाहिए", "hi")

    assert result.action == ActionType.RTO


def test_detects_tamil_reattempt():
    agent = ConversationAgent()

    result = agent.process_message("நாளை டெலிவரி செய்யுங்கள்", "ta")

    assert result.action == ActionType.REATTEMPT


def test_detects_hinglish_stop():
    agent = ConversationAgent()

    result = agent.process_message("Message mat karo", "hinglish")

    assert result.action == ActionType.OPT_OUT


def test_address_issue_starts_address_collection():
    agent = ConversationAgent()

    result = agent.process_message("My address is wrong")

    assert result.action == ActionType.REDIRECT
    assert agent.state == "collect_address"


def test_incomplete_pincode_is_rejected():
    agent = ConversationAgent()

    agent.process_message("My address is wrong")
    agent.process_message("Flat 302, Shanti Apartments")

    result = agent.process_message("41102")

    assert result.action == ActionType.REDIRECT
    assert "six-digit" in result.response.lower()


def test_valid_pincode_requests_serviceability_check():
    agent = ConversationAgent()

    agent.process_message("My address is wrong")
    agent.process_message("Flat 302, Shanti Apartments")

    result = agent.process_message("411021")

    assert agent.state == "check_serviceability"
    assert result.action == ActionType.CHECK_SERVICEABILITY
    assert result.pincode == "411021"


def test_confirmed_address_returns_address_update():
    agent = ConversationAgent()

    agent.process_message("My address is wrong")
    agent.process_message("Flat 302, Shanti Apartments")
    agent.process_message("411021")

    # Simulate backend confirming serviceability
    agent.process_message("serviceable")

    result = agent.process_message("Yes, correct")

    assert result.action == ActionType.ADDRESS_UPDATE
    assert result.pincode == "411021"
    assert agent.state == "idle"


def test_stop_works_during_address_collection():
    agent = ConversationAgent()

    agent.process_message("My address is wrong")

    result = agent.process_message("STOP")

    assert result.action == ActionType.OPT_OUT
    assert agent.state == "idle"


def test_extract_address_details():
    agent = ConversationAgent()

    result = agent.extract_address_details(
        "Flat 302, Shanti Apartments, Sector 21, near SBI ATM, 411021"
    )

    assert result["line1"] == (
        "Flat 302, Shanti Apartments, Sector 21"
    )
    assert result["landmark"] == "near SBI ATM"
    assert result["pincode"] == "411021"
    assert result["city"] is None


def test_address_is_not_updated_before_confirmation():
    agent = ConversationAgent()

    agent.process_message("My address is wrong")
    agent.process_message(
        "Flat 302, Shanti Apartments, near SBI ATM"
    )
    agent.process_message("411021")

    # Address cannot be updated before serviceability is checked
    assert agent.state == "check_serviceability"

    # Simulate successful serviceability check
    result = agent.process_message("serviceable")

    assert result.action == ActionType.REDIRECT
    assert agent.state == "confirm_address"

    # Ambiguous response must not update address
    result = agent.process_message("Maybe")

    assert result.action == ActionType.REDIRECT


def test_address_update_only_after_explicit_confirmation():
    agent = ConversationAgent()

    agent.process_message("My address is wrong")
    agent.process_message(
        "Flat 302, Shanti Apartments, near SBI ATM"
    )
    agent.process_message("411021")

    # First, serviceability must be confirmed
    result = agent.process_message("serviceable")

    assert result.action == ActionType.REDIRECT

    # Customer explicitly confirms the address
    result = agent.process_message("Yes, correct")

    assert result.action == ActionType.ADDRESS_UPDATE
    assert result.pincode == "411021"
    assert agent.state == "idle"


def test_unserviceable_pincode_does_not_allow_address_update():
    agent = ConversationAgent()

    agent.process_message("My address is wrong")
    agent.process_message(
        "Flat 302, Shanti Apartments, near SBI ATM"
    )
    agent.process_message("411021")

    result = agent.process_message("unserviceable")

    assert result.action == ActionType.REDIRECT
    assert agent.state == "idle"
    assert result.reason == "Pincode is not serviceable"


def test_unknown_serviceability_result_does_not_allow_update():
    agent = ConversationAgent()

    agent.process_message("My address is wrong")
    agent.process_message("Flat 302, Shanti Apartments")
    agent.process_message("411021")

    result = agent.process_message("unknown")

    assert result.action == ActionType.REDIRECT
    assert agent.state == "check_serviceability"
    assert result.reason == (
        "Pincode serviceability could not be verified"
    )
