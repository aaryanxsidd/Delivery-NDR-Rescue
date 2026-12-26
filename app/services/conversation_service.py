
import hashlib
import json

from app.agents.conversation_agent import ConversationAgent
from app.services.tms_client import TMSClient
from app.models.agent_decision import AgentDecision, ActionType
from app import database


class ConversationService:

    def __init__(
        self,
        tms_client: TMSClient,
        conversation_id: str | None = None
    ):
        self.agent = ConversationAgent()
        self.tms_client = tms_client
        self.conversation_id = conversation_id

        self.pending_reattempt = None

        # Restore a pending request when a conversation is resumed.
        if self.conversation_id:
            self._restore_pending_reattempt()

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

        if not pending:
            return None

        # Prevent a pending request from being applied to another AWB.
        if pending["awb"] != awb:
            return AgentDecision(
                action=ActionType.REDIRECT,
                response=(
                    "This confirmation belongs to a different shipment. "
                    "Please contact our operations team for assistance."
                ),
                language="en"
            )

        try:
            self.tms_client.reattempt_shipment(
                awb=awb,
                date=pending["date"],
                slot=pending["slot"],
                note="Customer confirmed delivery reattempt",
                idempotency_key=(
                    f"reattempt-{awb}-"
                    f"{pending['date']}-{pending['slot']}"
                )
            )

        except Exception:
            return AgentDecision(
                action=ActionType.REATTEMPT,
                response=(
                    "We couldn't schedule your delivery right now. "
                    "Your requested date and slot are saved. "
                    "Please reply YES to retry or contact our "
                    "operations team for assistance."
                ),
                language="en",
                date=pending["date"],
                slot=pending["slot"]
            )

        decision = AgentDecision(
            action=ActionType.REATTEMPT,
            response=(
                f"Your delivery reattempt has been scheduled for "
                f"{pending['date']} during the {pending['slot']} slot."
            ),
            language="en",
            date=pending["date"],
            slot=pending["slot"]
        )

        self._clear_pending_reattempt()
        self._reset_reattempt_agent()

        return decision

    def process_message(self, awb: str, message: str):
        """Process a customer message and coordinate TMS operations."""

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
                    self.pending_reattempt = {
                        "awb": awb,
                        "date": intent.date,
                        "slot": intent.slot
                    }

                    self._save_pending_reattempt()

                    return intent.model_copy(update={
                        "response": (
                            f"Please confirm delivery on {intent.date} "
                            f"during the {intent.slot} slot. "
                            "Reply YES to confirm or NO to cancel."
                        )
                    })

                else:
                    return intent.model_copy(update={
                        "response": (
                            "Please confirm the proposed delivery date "
                            "and slot by replying YES, or reply NO to cancel."
                        )
                    })

            else:
                decision = None

            if decision is None:

                if self._is_positive_confirmation(message):
                    return self._schedule_pending_reattempt(awb)

                if self._is_negative_confirmation(message):
                    self._clear_pending_reattempt()
                    self._reset_reattempt_agent()

                    return AgentDecision(
                        action=ActionType.CLOSE_POLITELY,
                        response=(
                            "No problem. Your delivery reattempt "
                            "request has been cancelled."
                        ),
                        language="en"
                    )

        else:
            decision = self.agent.process_message(message)

        # 2. Check pincode serviceability.
        if decision.action == ActionType.CHECK_SERVICEABILITY:

            try:
                result = self.tms_client.check_pincode_serviceability(
                    decision.pincode
                )

                is_serviceable = result.get("serviceable", False)

                if is_serviceable:
                    decision = self.agent.process_message("serviceable")
                else:
                    decision = self.agent.process_message("unserviceable")

            except Exception:
                return decision.model_copy(update={
                    "response": (
                        "We are currently unable to verify delivery "
                        "availability. Our operations team will assist you."
                    )
                })

        # 3. Update address after customer confirmation.
        if decision.action == ActionType.ADDRESS_UPDATE:

            try:
                self.tms_client.update_address(
                    awb=awb,
                    line1=decision.line1,
                    landmark=decision.landmark,
                    city=decision.city,
                    pincode=decision.pincode,
                    idempotency_key=self._address_idempotency_key(
                        awb,
                        decision
                    )
                )

            except Exception:
                self.agent.state = "confirm_address"

                return decision.model_copy(update={
                    "response": (
                        "We couldn't update your address right now. "
                        "Your details are saved. Please try confirming "
                        "again shortly, or our operations team can assist."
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
                    "response": (
                        f"Please confirm delivery on {decision.date} "
                        f"during the {decision.slot} slot. "
                        "Reply YES to confirm or NO to cancel."
                    )
                })

        # 5. Convert COD to prepaid.
        elif decision.action == ActionType.PREPAID:

            try:
                self.tms_client.convert_to_prepaid(
                    awb=awb,
                    idempotency_key=f"prepaid-{awb}"
                )

            except Exception:
                return decision.model_copy(update={
                    "response": (
                        "We couldn't process your prepaid request right now. "
                        "Please try again shortly."
                    )
                })

        # 6. Mark shipment as RTO.
        elif decision.action == ActionType.RTO:

            try:
                self.tms_client.mark_rto(
                    awb=awb,
                    reason="Customer refused delivery",
                    idempotency_key=f"rto-{awb}"
                )

            except Exception:
                return decision.model_copy(update={
                    "response": (
                        "We couldn't complete your request right now. "
                        "Our operations team will assist you."
                    )
                })

        # 7. Opt customer out.
        elif decision.action == ActionType.OPT_OUT:

            try:
                self.tms_client.opt_out_customer(
                    awb=awb,
                    idempotency_key=f"optout-{awb}"
                )

            except Exception:
                return decision.model_copy(update={
                    "response": (
                        "We couldn't complete the opt-out request right now. "
                        "Please try again or contact our support team."
                    )
                })

        return decision
