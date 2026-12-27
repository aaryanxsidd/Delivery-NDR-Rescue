
import hashlib
import json
from datetime import datetime, timezone

from app.agents.conversation_agent import (
    ConversationAgent,
    SLOT_LABELS,
    SUPPORTED_LANGUAGES,
)
from app.services.tms_client import TMSClient
from app.services.brand_policy import (
    get_brand_policy,
    is_action_allowed,
    load_brand_policies,
)
from app.config import settings
from app.models.agent_decision import AgentDecision, ActionType
from app import database


SERVICE_MESSAGES = {
    "reattempt_wrong_awb": {
        "en": "This confirmation belongs to a different shipment. Please contact our operations team for assistance.",
        "hi": "यह पुष्टि किसी अन्य शिपमेंट से संबंधित है। सहायता के लिए कृपया हमारी ऑपरेशंस टीम से संपर्क करें।",
        "hinglish": "Yeh confirmation kisi aur shipment ke liye hai. Madad ke liye hamari operations team se contact karein.",
        "ta": "இந்த உறுதிப்படுத்தல் வேறு பார்சலுக்கானது. உதவிக்கு எங்கள் குழுவைத் தொடர்பு கொள்ளவும்.",
    },
    "reattempt_failed": {
        "en": "We couldn't schedule your delivery right now. Your requested date and slot are saved. Please reply YES to retry or contact our operations team for assistance.",
        "hi": "हम अभी आपकी डिलीवरी शेड्यूल नहीं कर पाए। आपकी तारीख और समय सुरक्षित हैं। पुनः प्रयास के लिए कृपया YES लिखें या हमारी ऑपरेशंस टीम से संपर्क करें।",
        "hinglish": "Hum abhi delivery schedule nahi kar paaye. Aapki date aur slot save hain. Dobara try karne ke liye YES reply karein ya operations team se contact karein.",
        "ta": "தற்போது உங்கள் டெலிவரியை திட்டமிட முடியவில்லை. உங்கள் தேதி மற்றும் நேரம் சேமிக்கப்பட்டுள்ளது. மீண்டும் முயற்சிக்க YES எனப் பதிலளிக்கவும்.",
    },
    "reattempt_scheduled": {
        "en": "Your delivery reattempt has been scheduled for {date} during the {slot} slot.",
        "hi": "आपकी पुनः डिलीवरी {date} को {slot} के समय के लिए शेड्यूल कर दी गई है।",
        "hinglish": "Aapka delivery reattempt {date} ko {slot} slot mein schedule ho gaya hai.",
        "ta": "உங்கள் மறு டெலிவரி {date} அன்று {slot} நேரத்தில் திட்டமிடப்பட்டுள்ளது.",
    },
    "reattempt_confirm_prompt": {
        "en": "Please confirm delivery on {date} during the {slot} slot. Reply YES to confirm or NO to cancel.",
        "hi": "कृपया {date} को {slot} के समय डिलीवरी की पुष्टि करें। पुष्टि के लिए YES या रद्द करने के लिए NO लिखें।",
        "hinglish": "Kripya {date} ko {slot} slot mein delivery confirm karein. Confirm karne ke liye YES ya cancel karne ke liye NO reply karein.",
        "ta": "{date} அன்று {slot} நேரத்தில் டெலிவரியை உறுதிப்படுத்தவும். உறுதிப்படுத்த YES அல்லது ரத்து செய்ய NO எனப் பதிலளிக்கவும்.",
    },
    "reattempt_confirm_short": {
        "en": "Please confirm the proposed delivery date and slot by replying YES, or reply NO to cancel.",
        "hi": "कृपया प्रस्तावित डिलीवरी तारीख और समय की पुष्टि के लिए YES लिखें, या रद्द करने के लिए NO लिखें।",
        "hinglish": "Kripya delivery date aur slot confirm karne ke liye YES reply karein, ya cancel karne ke liye NO reply karein.",
        "ta": "பரிந்துரைக்கப்பட்ட டெலிவரி தேதி மற்றும் நேரத்தை உறுதிப்படுத்த YES எனவும், ரத்து செய்ய NO எனவும் பதிலளிக்கவும்.",
    },
    "reattempt_cancelled": {
        "en": "No problem. Your delivery reattempt request has been cancelled.",
        "hi": "कोई बात नहीं। आपका पुनः डिलीवरी अनुरोध रद्द कर दिया गया है।",
        "hinglish": "Koi baat nahi. Aapka delivery reattempt request cancel kar diya gaya hai.",
        "ta": "பரவாயில்லை. உங்கள் மறு டெலிவரி கோரிக்கை ரத்து செய்யப்பட்டுள்ளது.",
    },
    "serviceability_error": {
        "en": "We are currently unable to verify delivery availability. Our operations team will assist you.",
        "hi": "हम अभी डिलीवरी उपलब्धता की पुष्टि करने में असमर्थ हैं। हमारी ऑपरेशंस टीम आपकी सहायता करेगी।",
        "hinglish": "Hum abhi delivery availability verify nahi kar pa rahe hain. Hamari operations team aapki madad karegi.",
        "ta": "தற்போது டெலிவரி கிடைப்பதை சரிபார்க்க முடியவில்லை. எங்கள் குழு உங்களுக்கு உதவும்.",
    },
    "address_update_failed": {
        "en": "We couldn't update your address right now. Your details are saved. Please try confirming again shortly, or our operations team can assist.",
        "hi": "हम अभी आपका पता अपडेट नहीं कर पाए। आपका विवरण सुरक्षित है। कृपया कुछ देर बाद पुनः पुष्टि करें, या हमारी ऑपरेशंस टीम मदद करेगी।",
        "hinglish": "Hum abhi aapka address update nahi kar paaye. Aapki details save hain. Kripya thodi der mein dobara confirm karein.",
        "ta": "தற்போது உங்கள் முகவரியைப் புதுப்பிக்க முடியவில்லை. உங்கள் விவரங்கள் சேமிக்கப்பட்டுள்ளன. சிறிது நேரம் கழித்து மீண்டும் உறுதிப்படுத்தவும்.",
    },
    "prepaid_failed": {
        "en": "We couldn't process your prepaid request right now. Please try again shortly.",
        "hi": "हम अभी आपका प्रीपेड अनुरोध प्रोसेस नहीं कर पाए। कृपया कुछ देर बाद पुनः प्रयास करें।",
        "hinglish": "Hum abhi aapka prepaid request process nahi kar paaye. Kripya thodi der mein dobara try karein.",
        "ta": "தற்போது உங்கள் prepaid கோரிக்கையை செயல்படுத்த முடியவில்லை. சிறிது நேரம் கழித்து மீண்டும் முயற்சிக்கவும்.",
    },
    "rto_failed": {
        "en": "We couldn't complete your request right now. Our operations team will assist you.",
        "hi": "हम अभी आपका अनुरोध पूरा नहीं कर पाए। हमारी ऑपरेशंस टीम आपकी सहायता करेगी।",
        "hinglish": "Hum abhi aapka request complete nahi kar paaye. Hamari operations team aapki madad karegi.",
        "ta": "தற்போது உங்கள் கோரிக்கையை முடிக்க முடியவில்லை. எங்கள் குழு உங்களுக்கு உதவும்.",
    },
    "opt_out_failed": {
        "en": "We couldn't complete the opt-out request right now. Please try again or contact our support team.",
        "hi": "हम अभी ऑप्ट-आउट अनुरोध पूरा नहीं कर पाए। कृपया पुनः प्रयास करें या हमारी सपोर्ट टीम से संपर्क करें।",
        "hinglish": "Hum abhi opt-out request complete nahi kar paaye. Kripya dobara try karein ya support team se contact karein.",
        "ta": "தற்போது செய்தி நிறுத்தக் கோரிக்கையை முடிக்க முடியவில்லை. மீண்டும் முயற்சிக்கவும் அல்லது எங்கள் குழுவைத் தொடர்பு கொள்ளவும்.",
    },
    "brand_action_disabled": {
        "en": "That option is currently not enabled for {brand}. Please let us know if you would like to try another delivery option, or our operations team can assist.",
        "hi": "यह विकल्प वर्तमान में {brand} के लिए सक्षम नहीं है। कृपया बताएं कि क्या आप कोई अन्य डिलीवरी विकल्प चुनना चाहेंगे, या हमारी ऑपरेशंस टीम सहायता करेगी।",
        "hinglish": "Yeh option abhi {brand} ke liye enabled nahi hai. Kripya batayein agar aap koi aur delivery option choose karna chahte hain, ya hamari operations team madad karegi.",
        "ta": "இந்த விருப்பம் தற்போது {brand} நிறுவனத்திற்கு அனுமதிக்கப்படவில்லை. வேறு டெலிவரி விருப்பத்தைத் தேர்வு செய்யலாம் அல்லது எங்கள் குழு உதவும்.",
    },
}


def _service_msg(key: str, language: str = "en", **kwargs) -> str:
    lang = language if language in SUPPORTED_LANGUAGES else "en"
    template = SERVICE_MESSAGES[key].get(lang, SERVICE_MESSAGES[key]["en"])
    if "slot" in kwargs and kwargs["slot"]:
        kwargs["slot"] = SLOT_LABELS.get(lang, SLOT_LABELS["en"]).get(
            kwargs["slot"], kwargs["slot"]
        )
    return template.format(**kwargs) if kwargs else template


class ConversationService:

    def __init__(
        self,
        tms_client: TMSClient,
        conversation_id: str | None = None,
        brand: str | None = None,
    ):
        self.agent = ConversationAgent()
        self.tms_client = tms_client
        self.conversation_id = conversation_id
        self.brand = brand

        self.pending_reattempt = None
        self.last_tms_write_failed = False

        # Restore a pending request when a conversation is resumed.
        if self.conversation_id:
            self._restore_pending_reattempt()

    def _check_brand_action(self, awb: str, action: str, language: str) -> AgentDecision | None:
        """Enforce brand policy before executing any shipment action."""
        brand_name = self.brand
        if not brand_name:
            try:
                brand_name = database.get_brand_for_awb(awb)
            except Exception:
                brand_name = None
        overrides = load_brand_policies(settings.BRAND_POLICIES_JSON)
        if is_action_allowed(brand_name, action, overrides=overrides):
            return None
        policy = get_brand_policy(brand_name, overrides=overrides)
        try:
            database.add_shipment_event(
                awb=awb,
                event_type="brand_policy_blocked",
                actor="system",
                detail=f"Blocked action '{action}' by brand policy ({policy.brand_id})",
            )
        except Exception:
            pass
        return AgentDecision(
            action=ActionType.REDIRECT,
            response=_service_msg("brand_action_disabled", language, brand=policy.display_name),
            language=language,
        )

    @staticmethod
    def _address_idempotency_key(awb, decision):
        """Generate a stable key for the same address update."""

        address = {
            "line1": decision.line1,
            "landmark": decision.landmark,
            "city": decision.city,
            "pincode": decision.pincode
        }

        address_json = json.dumps(
            address,
            sort_keys=True,
            separators=(",", ":")
        )

        digest = hashlib.sha256(
            address_json.encode("utf-8")
        ).hexdigest()[:16]

        return f"address-{awb}-{digest}"

    def _save_pending_reattempt(self):
        """Persist pending confirmation in SQLite."""

        if not self.conversation_id or not self.pending_reattempt:
            return

        database.save_pending_reattempt(
            conversation_id=self.conversation_id,
            awb=self.pending_reattempt["awb"],
            reattempt_date=self.pending_reattempt["date"],
            reattempt_slot=self.pending_reattempt["slot"]
        )

    def _clear_pending_reattempt(self):
        """Clear pending confirmation from memory and SQLite."""

        self.pending_reattempt = None
        self.last_tms_write_failed = False

        if self.conversation_id:
            database.clear_pending_reattempt(self.conversation_id)

    def _restore_pending_reattempt(self):
        """Restore pending confirmation from SQLite."""

        pending = database.get_pending_reattempt(
            self.conversation_id
        )

        if not pending:
            return

        self.pending_reattempt = {
            "awb": pending["awb"],
            "date": pending["reattempt_date"],
            "slot": pending["reattempt_slot"]
        }

    @staticmethod
    def _is_positive_confirmation(message):
        positive_phrases = {
            "yes",
            "yes please",
            "yes confirm",
            "confirm",
            "confirmed",
            "correct",
            "okay",
            "ok",
            "sure",
            "haan",
            "haan ji",
            "हाँ",
            "हाँ सही है",
            "ஆம்",
            "சரியானது"
        }

        normalized = message.lower().strip().strip(".,!? ")

        return normalized in positive_phrases

    @staticmethod
    def _is_negative_confirmation(message):
        negative_phrases = {
            "no",
            "no thanks",
            "cancel",
            "don't confirm",
            "do not confirm",
            "not now",
            "nahi",
            "नहीं",
            "रद्द करें",
            "வேண்டாம்",
            "இல்லை"
        }

        normalized = message.lower().strip().strip(".,!? ")

        return normalized in negative_phrases

    def _reset_reattempt_agent(self):
        self.agent.state = "idle"
        self.agent.reattempt_date = None
        self.agent.reattempt_slot = None

    def _schedule_pending_reattempt(self, awb):
        """Schedule only after explicit customer confirmation."""

        pending = self.pending_reattempt
        lang = getattr(self.agent, "language", "en")

        if not pending:
            return None

        # Prevent a pending request from being applied to another AWB.
        if pending["awb"] != awb:
            return AgentDecision(
                action=ActionType.REDIRECT,
                response=_service_msg("reattempt_wrong_awb", lang),
                language=lang
            )

        idempotency_key = (
            f"reattempt-{awb}-"
            f"{pending['date']}-{pending['slot']}"
        )
        local_key = (
            f"{self.conversation_id}:{idempotency_key}"
            if self.conversation_id
            else idempotency_key
        )

        blocked = self._check_brand_action(awb, "reattempt", lang)
        if blocked is not None:
            self._clear_pending_reattempt()
            self._reset_reattempt_agent()
            return blocked

        attempt_started_at = datetime.now(timezone.utc).isoformat()
        try:
            cached = (
                database.get_idempotent_result(
                    local_key, awb=awb, operation="reattempt"
                )
                if self.conversation_id
                else None
            )
            if not cached:
                tms_result = self.tms_client.reattempt_shipment(
                    awb=awb,
                    date=pending["date"],
                    slot=pending["slot"],
                    note="Customer confirmed delivery reattempt",
                    idempotency_key=idempotency_key,
                )
                if self.conversation_id:
                    database.save_idempotent_result(
                        idempotency_key=local_key,
                        awb=awb,
                        operation="reattempt",
                        response_data=tms_result if isinstance(tms_result, dict) else None,
                    )

        except Exception:
            verify_fn = getattr(self.tms_client, "verify_write_outcome", None)
            verified = (
                verify_fn(
                    awb,
                    "reattempt",
                    {
                        "date": pending["date"],
                        "slot": pending["slot"],
                        "after": attempt_started_at,
                    },
                )
                if callable(verify_fn)
                else False
            )
            if verified is True:
                if self.conversation_id:
                    database.save_idempotent_result(
                        idempotency_key=local_key,
                        awb=awb,
                        operation="reattempt",
                        response_data={"verified": True},
                    )
            else:
                self.last_tms_write_failed = True
                return AgentDecision(
                    action=ActionType.REATTEMPT,
                    response=_service_msg("reattempt_failed", lang),
                    language=lang,
                    date=pending["date"],
                    slot=pending["slot"]
                )

        decision = AgentDecision(
            action=ActionType.REATTEMPT,
            response=_service_msg(
                "reattempt_scheduled",
                lang,
                date=pending["date"],
                slot=pending["slot"],
            ),
            language=lang,
            date=pending["date"],
            slot=pending["slot"]
        )

        self._clear_pending_reattempt()
        self._reset_reattempt_agent()

        return decision

    def process_message(self, awb: str, message: str):
        """Process a customer message and coordinate TMS operations."""

        self.last_tms_write_failed = False

        # 1. Handle an existing pending reattempt confirmation.
        if self.pending_reattempt is not None:

            # Process the message first to identify safety-critical
            # requests such as STOP and customer refusal.
            if (
                not self._is_positive_confirmation(message)
                and not self._is_negative_confirmation(message)
            ):
                intent = self.agent.process_message(message)

                if intent.action == ActionType.OPT_OUT:
                    self._clear_pending_reattempt()
                    return intent

                if intent.action == ActionType.RTO:
                    self._clear_pending_reattempt()

                    # Continue below to process the RTO request.
                    decision = intent

                elif intent.action == ActionType.PREPAID:
                    self._clear_pending_reattempt()

                    # Continue below to process the prepaid request.
                    decision = intent

                elif (
                    intent.action == ActionType.REATTEMPT
                    and intent.date
                    and intent.slot
                ):
                    blocked = self._check_brand_action(awb, "reattempt", intent.language)
                    if blocked is not None:
                        return blocked
                    self.pending_reattempt = {
                        "awb": awb,
                        "date": intent.date,
                        "slot": intent.slot
                    }

                    self._save_pending_reattempt()

                    return intent.model_copy(update={
                        "response": _service_msg(
                            "reattempt_confirm_prompt",
                            intent.language,
                            date=intent.date,
                            slot=intent.slot,
                        )
                    })

                else:
                    return intent.model_copy(update={
                        "response": _service_msg(
                            "reattempt_confirm_short",
                            intent.language,
                        )
                    })

            else:
                decision = None

            if decision is None:

                if self._is_positive_confirmation(message):
                    return self._schedule_pending_reattempt(awb)

                if self._is_negative_confirmation(message):
                    lang = getattr(self.agent, "language", "en")
                    self._clear_pending_reattempt()
                    self._reset_reattempt_agent()

                    return AgentDecision(
                        action=ActionType.CLOSE_POLITELY,
                        response=_service_msg("reattempt_cancelled", lang),
                        language=lang
                    )

        else:
            decision = self.agent.process_message(message)

        # 2. Check pincode serviceability.
        if decision.action == ActionType.CHECK_SERVICEABILITY:

            try:
                result = self.tms_client.check_pincode_serviceability(
                    decision.pincode
                )

                is_valid = result.get("valid", True) is not False
                is_serviceable = bool(result.get("serviceable", False)) and is_valid

                # Populate city only if TMS happens to include it; live TMS omits it.
                tms_city = result.get("city")
                if (
                    not self.agent.address.get("city")
                    and isinstance(tms_city, str)
                    and self.agent.validate_city(tms_city)
                ):
                    self.agent.address["city"] = tms_city.strip()

                if is_serviceable:
                    decision = self.agent.process_message(
                        "serviceable",
                        language=decision.language,
                    )
                else:
                    decision = self.agent.process_message(
                        "unserviceable",
                        language=decision.language,
                    )

            except Exception:
                self.last_tms_write_failed = True
                return decision.model_copy(update={
                    "response": _service_msg(
                        "serviceability_error",
                        decision.language,
                    )
                })

        # 3. Update address after customer confirmation.
        if decision.action == ActionType.ADDRESS_UPDATE:
            blocked = self._check_brand_action(awb, "address_update", decision.language)
            if blocked is not None:
                return blocked
            address_key = self._address_idempotency_key(awb, decision)
            local_key = (
                f"{self.conversation_id}:{address_key}"
                if self.conversation_id
                else address_key
            )
            try:
                cached = (
                    database.get_idempotent_result(
                        local_key, awb=awb, operation="address_update"
                    )
                    if self.conversation_id
                    else None
                )
                if not cached:
                    tms_result = self.tms_client.update_address(
                        awb=awb,
                        line1=decision.line1,
                        landmark=decision.landmark,
                        city=decision.city,
                        pincode=decision.pincode,
                        idempotency_key=address_key,
                    )
                    if self.conversation_id:
                        database.save_idempotent_result(
                            idempotency_key=local_key,
                            awb=awb,
                            operation="address_update",
                            response_data=tms_result if isinstance(tms_result, dict) else None,
                        )

            except Exception:
                verify_fn = getattr(self.tms_client, "verify_write_outcome", None)
                verified = (
                    verify_fn(
                        awb,
                        "address_update",
                        {"pincode": decision.pincode, "line1": decision.line1},
                    )
                    if callable(verify_fn)
                    else False
                )
                if verified is True:
                    if self.conversation_id:
                        database.save_idempotent_result(
                            idempotency_key=local_key,
                            awb=awb,
                            operation="address_update",
                            response_data={"verified": True},
                        )
                else:
                    self.last_tms_write_failed = True
                    self.agent.state = "confirm_address"

                    return decision.model_copy(update={
                        "response": _service_msg(
                            "address_update_failed",
                            decision.language,
                        )
                    })

        # 4. Collect reattempt details and request confirmation.
        elif decision.action == ActionType.REATTEMPT:

            if decision.date and decision.slot:

                self.pending_reattempt = {
                    "awb": awb,
                    "date": decision.date,
                    "slot": decision.slot
                }

                self._save_pending_reattempt()

                # Do not call the TMS before confirmation.
                return decision.model_copy(update={
                    "response": _service_msg(
                        "reattempt_confirm_prompt",
                        decision.language,
                        date=decision.date,
                        slot=decision.slot,
                    )
                })

        # 5. Convert COD to prepaid.
        elif decision.action == ActionType.PREPAID:
            blocked = self._check_brand_action(awb, "prepaid", decision.language)
            if blocked is not None:
                return blocked
            prepaid_key = f"prepaid-{awb}"
            local_key = (
                f"{self.conversation_id}:{prepaid_key}"
                if self.conversation_id
                else prepaid_key
            )
            try:
                cached = (
                    database.get_idempotent_result(
                        local_key, awb=awb, operation="prepaid"
                    )
                    if self.conversation_id
                    else None
                )
                if not cached:
                    tms_result = self.tms_client.convert_to_prepaid(
                        awb=awb,
                        idempotency_key=prepaid_key,
                    )
                    if self.conversation_id:
                        database.save_idempotent_result(
                            idempotency_key=local_key,
                            awb=awb,
                            operation="prepaid",
                            response_data=tms_result if isinstance(tms_result, dict) else None,
                        )

            except Exception:
                verify_fn = getattr(self.tms_client, "verify_write_outcome", None)
                verified = (
                    verify_fn(awb, "prepaid", {})
                    if callable(verify_fn)
                    else False
                )
                if verified is True:
                    if self.conversation_id:
                        database.save_idempotent_result(
                            idempotency_key=local_key,
                            awb=awb,
                            operation="prepaid",
                            response_data={"verified": True},
                        )
                else:
                    self.last_tms_write_failed = True
                    self.agent.state = "confirm_prepaid"
                    return decision.model_copy(update={
                        "response": _service_msg(
                            "prepaid_failed",
                            decision.language,
                        )
                    })

        # 6. Mark shipment as RTO.
        elif decision.action == ActionType.RTO:
            blocked = self._check_brand_action(awb, "rto", decision.language)
            if blocked is not None:
                return blocked
            rto_key = f"rto-{awb}"
            local_key = (
                f"{self.conversation_id}:{rto_key}"
                if self.conversation_id
                else rto_key
            )
            try:
                cached = (
                    database.get_idempotent_result(
                        local_key, awb=awb, operation="rto"
                    )
                    if self.conversation_id
                    else None
                )
                if not cached:
                    tms_result = self.tms_client.mark_rto(
                        awb=awb,
                        reason="Customer refused delivery",
                        idempotency_key=rto_key,
                    )
                    if self.conversation_id:
                        database.save_idempotent_result(
                            idempotency_key=local_key,
                            awb=awb,
                            operation="rto",
                            response_data=tms_result if isinstance(tms_result, dict) else None,
                        )

            except Exception:
                verify_fn = getattr(self.tms_client, "verify_write_outcome", None)
                verified = (
                    verify_fn(awb, "rto", {})
                    if callable(verify_fn)
                    else False
                )
                if verified is True:
                    if self.conversation_id:
                        database.save_idempotent_result(
                            idempotency_key=local_key,
                            awb=awb,
                            operation="rto",
                            response_data={"verified": True},
                        )
                else:
                    self.last_tms_write_failed = True
                    return decision.model_copy(update={
                        "response": _service_msg(
                            "rto_failed",
                            decision.language,
                        )
                    })

        # 7. Opt customer out.
        elif decision.action == ActionType.OPT_OUT:
            optout_key = f"optout-{awb}"
            local_key = (
                f"{self.conversation_id}:{optout_key}"
                if self.conversation_id
                else optout_key
            )
            try:
                cached = (
                    database.get_idempotent_result(
                        local_key, awb=awb, operation="opt_out"
                    )
                    if self.conversation_id
                    else None
                )
                if not cached:
                    tms_result = self.tms_client.opt_out_customer(
                        awb=awb,
                        idempotency_key=optout_key,
                    )
                    if self.conversation_id:
                        database.save_idempotent_result(
                            idempotency_key=local_key,
                            awb=awb,
                            operation="opt_out",
                            response_data=tms_result if isinstance(tms_result, dict) else None,
                        )

            except Exception:
                verify_fn = getattr(self.tms_client, "verify_write_outcome", None)
                verified = (
                    verify_fn(awb, "opt_out", {})
                    if callable(verify_fn)
                    else False
                )
                if verified is True:
                    if self.conversation_id:
                        database.save_idempotent_result(
                            idempotency_key=local_key,
                            awb=awb,
                            operation="opt_out",
                            response_data={"verified": True},
                        )
                else:
                    self.last_tms_write_failed = True
                    return decision.model_copy(update={
                        "response": _service_msg(
                            "opt_out_failed",
                            decision.language,
                        )
                    })

        return decision
