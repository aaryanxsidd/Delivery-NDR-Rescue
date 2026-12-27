
from datetime import date

import pytest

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


# Phase 1: Multilingual responses, language detection & city extraction tests

def test_hindi_reattempt_responds_in_hindi():
    agent = make_agent()
    result = agent.process_message("कल डिलीवरी कर दीजिए")

    assert result.action == ActionType.REATTEMPT
    assert result.language == "hi"
    assert "सुबह" in result.response or "दोपहर" in result.response
    assert "morning" not in result.response.lower()


def test_hinglish_reattempt_responds_in_hinglish():
    agent = make_agent()
    result = agent.process_message("Kal deliver kar dena")

    assert result.action == ActionType.REATTEMPT
    assert result.language == "hinglish"
    assert "subah" in result.response.lower()
    assert "morning" not in result.response.lower()


def test_tamil_reattempt_responds_in_tamil():
    agent = make_agent()
    result = agent.process_message("நாளை டெலிவரி செய்யுங்கள்")

    assert result.action == ActionType.REATTEMPT
    assert result.language == "ta"
    assert "காலை" in result.response
    assert "morning" not in result.response.lower()


def test_language_persists_across_short_followup_turns():
    agent = ConversationAgent()

    first = agent.process_message("मेरा पता गलत है, Flat 12, MG Road")
    assert first.language == "hi"

    second = agent.process_message("560001")
    assert second.language == "hi"
    assert "पिनकोड" in second.response


def test_extract_address_details_extracts_and_normalizes_city():
    agent = ConversationAgent()

    result = agent.extract_address_details(
        "Flat 302, Indiranagar, Bangalore, near Metro Station, 560038"
    )

    assert result["city"] == "Bengaluru"
    assert result["pincode"] == "560038"
    assert result["landmark"] == "near Metro Station"
    assert "Indiranagar" in result["line1"]


def test_validate_city_accepts_valid_and_rejects_invalid():
    assert ConversationAgent.validate_city("Pune") is True
    assert ConversationAgent.validate_city("New Delhi") is True
    assert ConversationAgent.validate_city("12345") is False
    assert ConversationAgent.validate_city("") is False
    assert ConversationAgent.validate_city(None) is False


@pytest.mark.parametrize(
    "msg,expected_landmark,expected_pin",
    [
        ("Flat 21, MG Road, Apollo Hospital ke paas, Pune, 411001", "Apollo Hospital ke paas", "411001"),
        ("House 14, Sector 9, Metro Station ke samne, Delhi, 110001", "Metro Station ke samne", "110001"),
        ("Block B, Indiranagar, HDFC Bank ke saamne, Bengaluru, 560001", "HDFC Bank ke saamne", "560001"),
        ("Plot 8, Civil Lines, City Mall ke peeche, Jaipur, 302001", "City Mall ke peeche", "302001"),
        ("Room 5, Andheri West, Shiv Mandir ke baju, Mumbai, 400058", "Shiv Mandir ke baju", "400058"),
        ("मकान 12, गांधी नगर, मंदिर के पास, जयपुर, 302001", "मंदिर के पास", "302001"),
        ("फ्लैट 302, साकेत, मेट्रो स्टेशन के सामने, दिल्ली, 110017", "मेट्रो स्टेशन के सामने", "110017"),
        ("घर 9, पार्क स्ट्रीट, स्कूल के पीछे, कोलकाता, 700016", "स्कूल के पीछे", "700016"),
        ("12 Anna Nagar, பாரதி பூங்கா அருகில், Chennai, 600040", "பாரதி பூங்கா அருகில்", "600040"),
    ],
)
def test_extract_address_details_hindi_hinglish_and_tamil_landmarks(
    msg, expected_landmark, expected_pin
):
    agent = ConversationAgent()
    result = agent.extract_address_details(msg)
    assert result["landmark"] == expected_landmark
    assert result["pincode"] == expected_pin
    assert result["line1"] is not None and len(result["line1"]) > 3


def test_extract_address_details_ignores_generic_conversational_phrases():
    agent = ConversationAgent()
    result = agent.extract_address_details("Please deliver tomorrow morning, 560001")
    assert result["landmark"] is None
    assert result["pincode"] == "560001"


@pytest.mark.parametrize(
    "msg,expected_landmark",
    [
        ("Mera address sahi hai, lekin ghar mandir ke paas hai.", "mandir ke paas"),
        ("Ghar school ke saamne hai.", "school ke saamne"),
        ("My address is correct, but my house is near the temple.", "near the temple."),
        ("घर मंदिर के पास है।", "मंदिर के पास"),
    ],
)
def test_landmark_only_statements_do_not_pollute_line1(msg, expected_landmark):
    agent = ConversationAgent()
    result = agent.extract_address_details(msg)
    assert result["landmark"] == expected_landmark
    assert result["line1"] is None


def test_valid_line1_preserved_when_followed_by_landmark_only_message():
    agent = ConversationAgent()
    agent.process_message("My address is wrong, Flat 12, Sector 5")
    assert agent.address["line1"] == "Flat 12, Sector 5"

    agent.process_message("Mera address sahi hai, lekin ghar mandir ke paas hai.")
    assert agent.address["line1"] == "Flat 12, Sector 5"
    assert agent.address["landmark"] == "mandir ke paas"

