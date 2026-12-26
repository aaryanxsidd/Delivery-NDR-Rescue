
import re
from datetime import datetime, timedelta, timezone

from app.models.agent_decision import AgentDecision, ActionType


IST = timezone(timedelta(hours=5, minutes=30))


class ConversationAgent:

    def __init__(self):
        self.state = "idle"

        self.address = {
            "line1": None,
            "landmark": None,
            "city": None,
            "pincode": None
        }

        self.reattempt_date = None
        self.reattempt_slot = None

    def today(self):
        return datetime.now(IST).date()

    def extract_reattempt_date(self, text):
        today = self.today()

        date_patterns = [
            (
                ["day after tomorrow", "परसों", "நாளை மறுநாள்", "parso"],
                2
            ),
            (
                ["tomorrow", "कल", "நாளை", "kal"],
                1
            ),
            (
                ["today", "आज", "இன்று", "aaj"],
                0
            )
        ]

        for phrases, days_ahead in date_patterns:
            for phrase in phrases:
                if phrase.isascii():
                    # Match whole words to avoid accidental matches.
                    pattern = r"(?<!\w)" + re.escape(phrase) + r"(?!\w)"
                    if re.search(pattern, text):
                        return today + timedelta(days=days_ahead)
                elif phrase in text:
                    return today + timedelta(days=days_ahead)

        return None

    def extract_reattempt_slot(self, text):
        slots = {
            "morning": [
                "morning", "subah", "सुबह", "காலை"
            ],
            "afternoon": [
                "afternoon", "dopahar", "दोपहर", "மதியம்"
            ],
            "evening": [
                "evening", "shaam", "शाम", "மாலை"
            ]
        }

        for slot, phrases in slots.items():
            for phrase in phrases:
                if phrase.isascii():
                    pattern = r"(?<!\w)" + re.escape(phrase) + r"(?!\w)"
                    if re.search(pattern, text):
                        return slot
                elif phrase in text:
                    return slot

        return None

    def validate_reattempt_date(self, requested_date):
        if requested_date is None:
            return False

        today = self.today()
        maximum_date = today + timedelta(days=3)

        return (
            today <= requested_date <= maximum_date
            and requested_date.weekday() != 6
        )

    def build_reattempt_decision(self, language="en"):
        if self.reattempt_date is None:
            response = "Which date would you prefer for delivery?"

        elif self.reattempt_slot is None:
            response = (
                "Which delivery time slot works for you: "
                "morning, afternoon, or evening?"
            )

        else:
            response = (
                f"Please confirm delivery on "
                f"{self.reattempt_date.isoformat()} "
                f"during the {self.reattempt_slot} slot."
            )

        return AgentDecision(
            action=ActionType.REATTEMPT,
            response=response,
            language=language,
            date=(
                self.reattempt_date.isoformat()
                if self.reattempt_date else None
            ),
            slot=self.reattempt_slot
        )

    def extract_address_details(self, message: str):
        address_text = message.strip()

        pincode_match = re.search(
            r"(?<!\d)\d{6}(?!\d)",
            address_text
        )

        pincode = (
            pincode_match.group(0)
            if pincode_match else None
        )

        if pincode_match:
            address_text = address_text.replace(
                pincode_match.group(0), ""
            )

        landmark = None

        landmark_match = re.search(
            r"(?:near|opposite|beside|behind)\s+(.+?)(?=,|$)",
            address_text,
            re.IGNORECASE
        )

        if landmark_match:
            landmark = landmark_match.group(0).strip()
            address_text = address_text.replace(
                landmark_match.group(0), ""
            )

        address_text = address_text.strip(" ,")

        return {
            "line1": address_text or None,
            "landmark": landmark,
            "city": None,
            "pincode": pincode
        }

    def process_message(
        self,
        message: str,
        language: str = "en"
    ) -> AgentDecision:

        text = message.lower().strip()

        # 1. Handle opt-out requests first.
        stop_phrases = [
            "stop",
            "unsubscribe",
            "don't message me",
            "do not message me",
            "band karo",
            "message mat karo",
            "मैसेज मत करो",
            "संदेश बंद करो",
            "நிறுத்து",
            "செய்தி அனுப்பாதீர்கள்"
        ]

        if any(phrase in text for phrase in stop_phrases):
            self.state = "idle"
            self.reattempt_date = None
            self.reattempt_slot = None

            return AgentDecision(
                action=ActionType.OPT_OUT,
                response=(
                    "Understood. We will not send you "
                    "further delivery messages."
                ),
                language=language
            )

        # 2. Handle customer refusal.
        refusal_phrases = [
            "cancel",
            "don't want",
            "not interested",
            "refuse",
            "nahi chahiye",
            "order cancel",
            "नहीं चाहिए",
            "ऑर्डर कैंसल",
            "வேண்டாம்",
            "ரத்து செய்யுங்கள்"
        ]

        if any(phrase in text for phrase in refusal_phrases):
            self.state = "idle"
            self.reattempt_date = None
            self.reattempt_slot = None

            return AgentDecision(
                action=ActionType.RTO,
                response=(
                    "Understood. We will update the "
                    "delivery status accordingly."
                ),
                language=language,
                reason="Customer refused the order"
            )

        # 3. Handle delivery reattempt conversation.
        # Generic words such as "today" and "aaj" are deliberately
        # not standalone triggers. Otherwise, unrelated messages
        # like "What is the weather today?" get misclassified.

        reattempt_phrases = [
            "tomorrow",
            "day after tomorrow",
            "deliver later",
            "another day",
            "kal deliver",
            "kal bhej",
            "kal",
            "parso",
            "delivery today",
            "deliver today",
            "delivery aaj",
            "aaj deliver",
            "delivery tomorrow",
            "reschedule",
            "reattempt",
            "पुनः डिलीवरी",
            "कल",
            "परसों",
            "आज डिलीवरी",
            "நாளை",
            "நாளை மறுநாள்",
            "இன்று டெலிவரி",
            "டெலிவரி செய்யுங்கள்"
        ]

        has_date = self.extract_reattempt_date(text) is not None
        has_slot = self.extract_reattempt_slot(text) is not None

        is_reattempt_message = (
            any(phrase in text for phrase in reattempt_phrases)
            or has_slot
            or self.state == "collect_reattempt"
        )

        if is_reattempt_message:

            extracted_date = self.extract_reattempt_date(text)
            extracted_slot = self.extract_reattempt_slot(text)

            if extracted_date is not None:

                if not self.validate_reattempt_date(extracted_date):
                    self.reattempt_date = None
                    self.reattempt_slot = None
                    self.state = "collect_reattempt"

                    return AgentDecision(
                        action=ActionType.REDIRECT,
                        response=(
                            "That delivery date is unavailable. "
                            "Please choose a date from today "
                            "through the next three days, "
                            "excluding Sunday."
                        ),
                        language=language,
                        reason="Invalid delivery date"
                    )

                self.reattempt_date = extracted_date

            if extracted_slot is not None:
                self.reattempt_slot = extracted_slot

            self.state = "collect_reattempt"

            return self.build_reattempt_decision(language)

        # 4. Collect corrected address.
        if self.state == "collect_address":

            incomplete_pin = re.search(
                r"(?<!\d)\d{5}(?!\d)",
                text
            )

            if incomplete_pin:
                return AgentDecision(
                    action=ActionType.REDIRECT,
                    response=(
                        "The pincode appears incomplete. "
                        "Please share the correct six-digit pincode."
                    ),
                    language=language
                )

            extracted = self.extract_address_details(message)

            for field, value in extracted.items():
                if value:
                    self.address[field] = value

            if self.address["pincode"]:
                self.state = "check_serviceability"

                return AgentDecision(
                    action=ActionType.CHECK_SERVICEABILITY,
                    response=(
                        "Thank you. Let me check whether delivery "
                        "is available at your pincode."
                    ),
                    language=language,
                    line1=self.address["line1"],
                    landmark=self.address["landmark"],
                    city=self.address["city"],
                    pincode=self.address["pincode"]
                )

            return AgentDecision(
                action=ActionType.REDIRECT,
                response=(
                    "Thank you. Please also share "
                    "your six-digit pincode."
                ),
                language=language
            )

        # 5. Handle serviceability result from backend.
        if self.state == "check_serviceability":

            if text == "serviceable":
                self.state = "confirm_address"

                return AgentDecision(
                    action=ActionType.REDIRECT,
                    response=(
                        f"Your pincode {self.address['pincode']} "
                        "is serviceable. Please confirm that "
                        "your address details are correct."
                    ),
                    language=language,
                    line1=self.address["line1"],
                    landmark=self.address["landmark"],
                    city=self.address["city"],
                    pincode=self.address["pincode"]
                )

            if text == "unserviceable":
                self.state = "idle"

                return AgentDecision(
                    action=ActionType.REDIRECT,
                    response=(
                        "Unfortunately, delivery is not available "
                        "at this pincode. Our operations team "
                        "will review your request."
                    ),
                    language=language,
                    reason="Pincode is not serviceable"
                )

            return AgentDecision(
                action=ActionType.REDIRECT,
                response=(
                    "We are currently unable to verify delivery "
                    "availability. Our operations team will assist you."
                ),
                language=language,
                reason="Pincode serviceability could not be verified"
            )

        # 6. Confirm address before allowing update.
        if self.state == "confirm_address":

            positive_phrases = [
                "yes",
                "yes correct",
                "yes right",
                "correct",
                "right",
                "confirmed",
                "haan",
                "haan sahi hai",
                "sahi hai",
                "हाँ",
                "हाँ सही है",
                "सही है",
                "ஆம்",
                "சரியானது"
            ]

            negative_phrases = [
                "no",
                "wrong",
                "incorrect",
                "not correct",
                "nahi",
                "galat hai",
                "नहीं",
                "गलत है",
                "இல்லை"
            ]

            normalized_text = re.sub(
                r"[.!?,]",
                "",
                text
            ).strip()

            if normalized_text in positive_phrases:
                self.state = "idle"

                return AgentDecision(
                    action=ActionType.ADDRESS_UPDATE,
                    response=(
                        "Thank you. Your address details "
                        "are confirmed and ready for updating."
                    ),
                    language=language,
                    line1=self.address["line1"],
                    landmark=self.address["landmark"],
                    city=self.address["city"],
                    pincode=self.address["pincode"]
                )

            if normalized_text in negative_phrases:
                self.state = "collect_address"

                return AgentDecision(
                    action=ActionType.REDIRECT,
                    response=(
                        "Please share your corrected address and pincode."
                    ),
                    language=language
                )

            return AgentDecision(
                action=ActionType.REDIRECT,
                response=(
                    "Please reply Yes if the address is correct, "
                    "or No if it needs correction."
                ),
                language=language
            )

        # 7. Detect address issue.
        address_phrases = [
            "wrong address",
            "my address is wrong",
            "address is wrong",
            "address is incorrect",
            "address wrong",
            "address galat",
            "पता गलत",
            "முகவரி தவறு"
        ]

        if any(phrase in text for phrase in address_phrases):

            self.state = "collect_address"

            self.address = {
                "line1": None,
                "landmark": None,
                "city": None,
                "pincode": None
            }

            return AgentDecision(
                action=ActionType.REDIRECT,
                response=(
                    "Please share your complete address "
                    "and six-digit pincode."
                ),
                language=language
            )

        # 8. Detect prepaid request.
        prepaid_phrases = [
            "online payment",
            "pay online",
            "prepaid",
            "online pay",
            "online payment kar",
            "ऑनलाइन पेमेंट",
            "ऑनलाइन भुगतान",
            "ஆன்லைனில் பணம் செலுத்த"
        ]

        if any(phrase in text for phrase in prepaid_phrases):
            return AgentDecision(
                action=ActionType.PREPAID,
                response=(
                    "Sure! We can help you switch to prepaid payment."
                ),
                language=language
            )

        # 9. Unknown message.
        return AgentDecision(
            action=ActionType.REDIRECT,
            response=(
                "I'm sorry, I didn't quite understand. "
                "Could you explain your delivery issue?"
            ),
            language=language
        )
