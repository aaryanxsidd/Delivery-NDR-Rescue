
import re

from app.models.agent_decision import AgentDecision, ActionType


class ConversationAgent:

    def __init__(self):
        self.state = "idle"

        self.address = {
            "line1": None,
            "landmark": None,
            "city": None,
            "pincode": None
        }

    def extract_address_details(self, message: str):
        """Extract basic address components from a customer message."""

        address_text = message.strip()

        # Extract six-digit Indian pincode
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

        # Extract landmark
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

        # 1. Handle opt-out requests first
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

            return AgentDecision(
                action=ActionType.OPT_OUT,
                response=(
                    "Understood. We will not send you "
                    "further delivery messages."
                ),
                language=language
            )

        # 2. Handle customer refusal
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

            return AgentDecision(
                action=ActionType.RTO,
                response=(
                    "Understood. We will update the "
                    "delivery status accordingly."
                ),
                language=language,
                reason="Customer refused the order"
            )

        # 3. Collect corrected address
        if self.state == "collect_address":

            # Reject incomplete five-digit pincodes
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

            # Ask backend to check serviceability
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

        # 4. Handle serviceability result from backend
        if self.state == "check_serviceability":

            # Backend should explicitly notify the agent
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

            # Unknown result: do not proceed with address update
            return AgentDecision(
                action=ActionType.REDIRECT,
                response=(
                    "We are currently unable to verify delivery "
                    "availability. Our operations team will assist you."
                ),
                language=language,
                reason="Pincode serviceability could not be verified"
            )

        # 5. Confirm address before allowing update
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

        # 6. Detect address issue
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

        # 7. Detect delivery reattempt request
        reattempt_phrases = [
            "tomorrow",
            "deliver later",
            "another day",
            "kal deliver",
            "kal bhej",
            "कल भेज",
            "कल डिलीवर",
            "நாளை டெலிவரி",
            "நாளை அனுப்ப"
        ]

        if any(phrase in text for phrase in reattempt_phrases):

            return AgentDecision(
                action=ActionType.REATTEMPT,
                response=(
                    "Sure! Which delivery time slot works for you?"
                ),
                language=language
            )

        # 8. Detect prepaid request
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

        # 9. Unknown message
        return AgentDecision(
            action=ActionType.REDIRECT,
            response=(
                "I'm sorry, I didn't quite understand. "
                "Could you explain your delivery issue?"
            ),
            language=language
        )
