
from datetime import date

from app.agents.conversation_agent import ConversationAgent
from app.models.agent_decision import ActionType


def make_agent():
    agent = ConversationAgent()

    # Fixed Monday so tomorrow is Tuesday.
    agent.today = lambda: date(2026, 12, 28)

    return agent


def test_detects_delivery_reattempt():
    agent = make_agent()
    result = agent.process_message("I want delivery tomorrow")

    assert result.action == ActionType.REATTEMPT


def test_detects_customer_refusal():
    agent = ConversationAgent()
    result = agent.process_message("I don't want this order")

    assert result.action == ActionType.RTO


def test_detects_prepaid_request():
    agent = ConversationAgent()

    # First, the customer requests online payment.
    result = agent.process_message("I want to pay online")

    assert result.action == ActionType.REDIRECT
    assert agent.state == "confirm_prepaid"

    # The agent must wait for explicit confirmation.
    confirmation = agent.process_message("Yes")

    assert confirmation.action == ActionType.PREPAID
    assert agent.state == "idle"


def test_detects_stop_request():
    agent = ConversationAgent()
    result = agent.process_message("STOP")

    assert result.action == ActionType.OPT_OUT


def test_unknown_message_redirects():
    agent = ConversationAgent()
    result = agent.process_message("What is the weather today?")

    assert result.action == ActionType.REDIRECT


def test_detects_hinglish_reattempt():
    agent = make_agent()
    result = agent.process_message("Kal deliver kar dena", "hinglish")

    assert result.action == ActionType.REATTEMPT


def test_detects_hindi_refusal():
    agent = ConversationAgent()
    result = agent.process_message("मुझे यह ऑर्डर नहीं चाहिए", "hi")

    assert result.action == ActionType.RTO


def test_detects_tamil_reattempt():
    agent = make_agent()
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

    assert agent.state == "check_serviceability"

    result = agent.process_message("serviceable")

    assert result.action == ActionType.REDIRECT
    assert agent.state == "confirm_address"

    result = agent.process_message("Maybe")

    assert result.action == ActionType.REDIRECT


def test_address_update_only_after_explicit_confirmation():
    agent = ConversationAgent()
    agent.process_message("My address is wrong")
    agent.process_message(
        "Flat 302, Shanti Apartments, near SBI ATM"
    )
    agent.process_message("411021")

    result = agent.process_message("serviceable")

    assert result.action == ActionType.REDIRECT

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


# Delivery reattempt tests

def test_reattempt_extracts_tomorrow_date():
    agent = make_agent()

    result = agent.process_message("I want delivery tomorrow")

    assert result.action == ActionType.REATTEMPT
    assert result.date == "2026-12-29"
    assert result.slot is None


def test_reattempt_extracts_morning_slot():
    agent = make_agent()

    result = agent.process_message("Tomorrow morning")

    assert result.action == ActionType.REATTEMPT
    assert result.date == "2026-12-29"
    assert result.slot == "morning"


def test_reattempt_extracts_evening_slot():
    agent = make_agent()

    result = agent.process_message("Tomorrow evening")

    assert result.action == ActionType.REATTEMPT
    assert result.date == "2026-12-29"
    assert result.slot == "evening"


def test_reattempt_asks_for_missing_date():
    agent = make_agent()

    result = agent.process_message("Morning")

    assert result.action == ActionType.REATTEMPT
    assert result.date is None
    assert result.slot == "morning"
    assert "date" in result.response.lower()


def test_reattempt_asks_for_missing_slot():
    agent = make_agent()

    result = agent.process_message("I want delivery tomorrow")

    assert result.action == ActionType.REATTEMPT
    assert result.date == "2026-12-29"
    assert result.slot is None
    assert "slot" in result.response.lower()


def test_sunday_reattempt_date_is_rejected():
    agent = make_agent()

    # Monday 28 December + 6 days is Sunday 3 January.
    agent.today = lambda: date(2026, 12, 28)

    sunday = date(2027, 1, 3)

    assert agent.validate_reattempt_date(sunday) is False


def test_date_more_than_three_days_ahead_is_rejected():
    agent = make_agent()

    requested_date = date(2027, 1, 1)

    assert agent.validate_reattempt_date(requested_date) is False


def test_weather_today_does_not_start_reattempt():
    agent = make_agent()

    result = agent.process_message("What is the weather today?")

    assert result.action == ActionType.REDIRECT


def test_standalone_today_does_not_start_reattempt():
    agent = make_agent()

    result = agent.process_message("Today")

    assert result.action == ActionType.REDIRECT

# RTO false-positive regression tests

def test_negated_cancellation_does_not_trigger_rto():
    agent = ConversationAgent()
    result = agent.process_message(
        "I do not want to cancel my order"
    )

    assert result.action != ActionType.RTO


def test_not_interested_in_cancelling_does_not_trigger_rto():
    agent = ConversationAgent()
    result = agent.process_message(
        "I am not interested in cancelling"
    )

    assert result.action != ActionType.RTO


def test_question_about_cancellation_does_not_trigger_rto():
    agent = ConversationAgent()
    result = agent.process_message(
        "Why are you asking me to cancel?"
    )

    assert result.action != ActionType.RTO


def test_explicit_cancellation_still_triggers_rto():
    agent = ConversationAgent()
    result = agent.process_message(
        "Please cancel my order"
    )

    assert result.action == ActionType.RTO