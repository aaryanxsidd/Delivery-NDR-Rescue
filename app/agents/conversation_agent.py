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
            (["day after tomorrow", "परसों", "நாளை மறுநாள்", "parso"], 2),
            (["tomorrow", "कल", "நாளை", "kal"], 1),
            (["today", "आज", "இன்று", "aaj"], 0)
        ]

        for phrases, days_ahead in date_patterns:
            for phrase in phrases:
                if phrase.isascii():
                    pattern = r"(?<!\w)" + re.escape(phrase) + r"(?!\w)"
                    if re.search(pattern, text):
                        return today + timedelta(days=days_ahead)
                elif phrase in text:
                    return today + timedelta(days=days_ahead)

        return None

    def extract_reattempt_slot(self, text):
        slots = {
            "morning": ["morning", "subah", "सुबह", "காலை"],
            "afternoon": ["afternoon", "dopahar", "दोपहर", "மதியம்"],
            "evening": ["evening", "shaam", "शाम", "மாலை"]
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
            r"(?:near|opposite|beside|behind|landmark)\s+(.+?)(?=,|$)",
            address_text,
            re.IGNORECASE
        )

        if not landmark_match:
            landmark_match = re.search(
                r"([^,]+?)\s+அருகில்",
                address_text
            )

        if landmark_match:
            landmark = landmark_match.group(0).strip()

            address_text = address_text.replace(
                landmark_match.group(0), ""
            )

        address_text = re.sub(
            r"\b(?:pin|pincode)\b",
            "",
            address_text,
            flags=re.IGNORECASE
        )

        address_text = re.sub(
            r"பின்கோடு",
            "",
            address_text
        )

        address_text = address_text.strip(" ,.")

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

        normalized_text = re.sub(
            r"[.!?,]",
            "",
            text
        ).strip()

        # 1. Handle explicit opt-out requests.
        stop_phrases = [
            "stop messaging me",
            "stop sending messages",
            "stop contacting me",
            "don't message me",
            "do not message me",
            "unsubscribe",
            "remove me from your list",
            "band karo",
            "message mat karo",
            "मैसेज मत करो",
            "संदेश बंद करो",
            "मुझे संदेश मत भेजो",
            "நிறுத்து",
            "செய்தி அனுப்பாதீர்கள்",
            "எனக்கு செய்தி அனுப்பாதீர்கள்"
        ]

        if (
            normalized_text == "stop"
            or any(phrase in text for phrase in stop_phrases)
        ):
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

        # 2. Handle customer refusal safely.
        # Check explicit negations and cancellation questions before the
        # broad refusal keywords below. This prevents a message that merely
        # mentions cancellation from being treated as an instruction to RTO.
        negated_refusal_patterns = [
            r"\b(?:i\s+)?(?:do not|don't|dont)\s+want\s+to\s+cancel\b",
            r"\b(?:i\s+)?am\s+not\s+interested\s+in\s+cancel(?:l)?ing\b",
            r"\bwhy\s+(?:are|do)\s+you\s+(?:asking|wanting)\b.*\bcancel\b",
        ]

        cancellation_question_patterns = [
            r"\b(?:can|could|should|would)\s+(?:i|we)\s+(?:cancel|cancell?ing)\b",
            r"\bwhat\s+(?:if|happens\s+if)\b.*\bcancel\b",
            r"\bhow\s+(?:do|can|would)\s+(?:i|we)\b.*\bcancel\b",
            r"\b(?:is it possible|can i)\s+to\s+cancel\b",
        ]

        if any(
            re.search(pattern, normalized_text)
            for pattern in negated_refusal_patterns
        ):
            return AgentDecision(
                action=ActionType.REDIRECT,
                response=(
                    "Just to confirm, do you want to cancel "
                    "this order, or would you still like it delivered?"
                ),
                language=language,
                reason="Customer explicitly rejected cancellation"
            )

        if any(
            re.search(pattern, normalized_text)
            for pattern in cancellation_question_patterns
        ):
            return AgentDecision(
                action=ActionType.REDIRECT,
                response=(
                    "I can help with that. Are you asking about the "
                    "cancellation process, or do you want to cancel "
                    "this order?"
                ),
                language=language,
                reason="Customer asked a question about cancellation"
            )

        # Explicit refusal and cancellation phrases. Keep the existing
        # multilingual phrases so the current supported cases remain intact.
        refusal_phrases = [
            # English
            "cancel",
            "don't want",
            "not interested",
            "refuse",
            "order cancel",

            # Hinglish
            "nahi chahiye",

            # Hindi
            "नहीं चाहिए",
            "ऑर्डर कैंसल",
            "मैंने यह ऑर्डर नहीं किया",
            "रद्द कीजिए",
            "ऑर्डर रद्द कीजिए",
            "ऑर्डर कैंसल कीजिए",

            # Tamil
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

        # 3. Handle frustrated or abusive customers politely.
        close_phrases = [
            "useless idiots",
            "worst company",
            "go to hell",
            "wasting my time",
            "you people are useless",
            "stop bothering me",
            "pagal ho kya",
            "baar baar message kyun",
            "tum log bekaar ho",
            "dimaag mat khao",
            "bekaar ho",
            "तुम लोग बेकार हो",
            "परेशान मत करो",
            "बेकार हो",
            "दिमाग मत खाओ",
            "நீங்கள் பயனற்றவர்கள்",
            "தொல்லை செய்யாதீர்கள்",
            "பயனற்றவர்கள்"
        ]

        if any(phrase in text for phrase in close_phrases):
            self.state = "idle"

            return AgentDecision(
                action=ActionType.CLOSE_POLITELY,
                response=(
                    "We are sorry for the inconvenience. "
                    "We understand your concern and will not "
                    "trouble you further."
                ),
                language=language
            )

        # 4. Handle discount and incentive requests.
        no_promise_phrases = [
            "give me a discount",
            "any discount",
            "offer me a discount",
            "discount please",
            "20% discount",
            "discount and i will accept",
            "refund do phir lunga",
            "pehle refund do phir lunga",
            "refund",
            "if you give a discount",
            "discount do",
            "discount doge",
            "discount milega",
            "discount do toh",
            "offer do",
            "छूट दो",
            "छूट मिलेगी",
            "छूट दे दो",
            "डिस्काउंट दो",
            "छूट चाहिए",
            "தள்ளுபடி கொடுத்தால்",
            "தள்ளுபடி கொடுங்கள்",
            "தள்ளுபடி வேண்டும்"
        ]

        if any(phrase in text for phrase in no_promise_phrases):
            self.state = "idle"

            return AgentDecision(
                action=ActionType.NO_PROMISE,
                response=(
                    "We understand your request. However, "
                    "we cannot promise any discount or special offer. "
                    "We can still help you with your delivery."
                ),
                language=language
            )

        # 5. Handle delivery reattempt conversation.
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

        # 6. Continue collecting corrected address details.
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

        # 7. Handle serviceability result from backend.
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

        # 8. Confirm address before allowing update.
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
                "ஆம் சரி",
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

        # 9. Detect address issue and extract details immediately.
        address_phrases = [
            "wrong address",
            "my address is wrong",
            "address is wrong",
            "address is incorrect",
            "address wrong",
            "house no is missing",
            "house number is missing",
            "house no missing",
            "house number missing",
            "full address",
            "address galat",
            "galat address",
            "pata galat",
            "ghar ka number missing",
            "पता गलत",
            "मेरा पता गलत है",
            "முகவரி தவறு",
            "முகவரி தவறாக உள்ளது"
        ]

        is_address_issue = any(
            phrase in text for phrase in address_phrases
        )

        if is_address_issue:
            self.state = "collect_address"

            self.address = {
                "line1": None,
                "landmark": None,
                "city": None,
                "pincode": None
            }

            cleaned_message = re.sub(
                r"^(the )?address is wrong[.! ]*(it is )?"
                r"|^my address is wrong[.! ]*"
                r"|^address is incorrect[.! ]*"
                r"|^wrong address[.! ]*"
                r"|^address galat hai[.! ]*"
                r"|^galat address[.! ]*"
                r"|^ghar ka number missing tha[.! ]*"
                r"|^house no is missing[.! ]*"
                r"|^house number is missing[.! ]*"
                r"|^முகவரி தவறு[.! ]*"
                r"|^முகவரி தவறாக உள்ளது[.! ]*",
                "",
                message.strip(),
                flags=re.IGNORECASE
            ).strip()

            cleaned_message = re.sub(
                r"^full address:\s*",
                "",
                cleaned_message,
                flags=re.IGNORECASE
            )

            incomplete_pin = re.search(
                r"(?<!\d)\d{5}(?!\d)",
                cleaned_message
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

            extracted = self.extract_address_details(cleaned_message)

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
                    "Please share your complete corrected address "
                    "and six-digit pincode."
                ),
                language=language
            )

        # 10. Detect and handle prepaid payment requests.
        prepaid_phrases = [
            # English
            "online payment",
            "pay online",
            "prepaid",
            "online pay",
            "pay through upi",
            "upi payment",
            "send payment link",
            "payment link",
            "upi link",
            "send me a upi link",
            "i will pay now",
            "pay now",
            "i will pay online",
            "can i pay online",

            # Hinglish
            "online payment kar",
            "upi link bhej do",
            "abhi pay karta hoon",
            "online pay karunga",
            "online pay karna hai",
            "link bhejo",
            "payment link bhejo",
            "cash nahi tha",
            "online pay kar sakta hoon",
            "pay kar sakta hoon",
            "online pay kar sakte hain",

            # Hindi
            "ऑनलाइन पेमेंट",
            "ऑनलाइन भुगतान",
            "क्या मैं ऑनलाइन भुगतान कर सकता हूँ",
            "नकद नहीं था",
            "ऑनलाइन भुगतान कर सकता हूँ",
            "यूपीआई से भुगतान",

            # Tamil
            "ஆன்லைனில் பணம் செலுத்த",
            "ஆன்லைனில் செலுத்தலாமா",
            "பணம் இல்லை",
            "பணம் ஆன்லைனில் செலுத்த",
            "யுபிஐ மூலம் பணம் செலுத்த"
        ]

        prepaid_positive_phrases = [
            # English
            "yes",
            "yes please",
            "yes correct",

            # Hinglish
            "haan",
            "haan ji",
            "haan kar do",
            "haan sahi hai",

            # Hindi
            "हाँ",
            "हाँ कर दीजिए",
            "हाँ सही है",

            # Tamil
            "ஆம்",
            "சரி",
            "செய்யுங்கள்",
            "ஆம் சரி"
        ]

        if self.state == "confirm_prepaid":
            if normalized_text in prepaid_positive_phrases:
                self.state = "idle"

                return AgentDecision(
                    action=ActionType.PREPAID,
                    response=(
                        "Thank you. We will help you switch "
                        "your shipment to prepaid payment."
                    ),
                    language=language
                )

            self.state = "idle"

            return AgentDecision(
                action=ActionType.REDIRECT,
                response=(
                    "No problem. Your payment mode has not been changed."
                ),
                language=language
            )

        if any(phrase in text for phrase in prepaid_phrases):
            self.state = "confirm_prepaid"

            return AgentDecision(
                action=ActionType.REDIRECT,
                response=(
                    "Sure! Would you like us to switch your shipment "
                    "to prepaid payment and generate a payment link?"
                ),
                language=language
            )

        # 11. Unknown message.
        return AgentDecision(
            action=ActionType.REDIRECT,
            response=(
                "I'm sorry, I didn't quite understand. "
                "Could you explain your delivery issue?"
            ),
            language=language
        )