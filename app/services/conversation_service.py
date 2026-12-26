
import hashlib
import json

from app.agents.conversation_agent import ConversationAgent
from app.services.tms_client import TMSClient
from app.models.agent_decision import ActionType


class ConversationService:

    def __init__(self, tms_client: TMSClient):
        self.agent = ConversationAgent()
        self.tms_client = tms_client

    @staticmethod
    def _address_idempotency_key(awb, decision):
        """
        Generate the same key when retrying the same address,
        but a different key when the address changes.
        """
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

    def process_message(self, awb: str, message: str):
        """Process a customer message and coordinate TMS operations."""

        decision = self.agent.process_message(message)

        # 1. Check pincode serviceability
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

        # 2. Update address after customer confirmation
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
                # Keep the confirmed address so the customer can retry.
                self.agent.state = "confirm_address"

                return decision.model_copy(update={
                    "response": (
                        "We couldn't update your address right now. "
                        "Your details are saved. Please try confirming "
                        "again shortly, or our operations team can assist."
                    )
                })

        # 3. Schedule a delivery reattempt
        elif decision.action == ActionType.REATTEMPT:

            if decision.date and decision.slot:
                try:
                    self.tms_client.reattempt_shipment(
                        awb=awb,
                        date=decision.date,
                        slot=decision.slot,
                        note="Customer requested delivery reattempt",
                        idempotency_key=f"reattempt-{awb}-{decision.date}-{decision.slot}"
                    )

                except Exception:
                    return decision.model_copy(update={
                        "response": (
                            "We couldn't schedule your delivery right now. "
                            "Please try again shortly."
                        )
                    })

        # 4. Convert COD to prepaid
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

        # 5. Mark shipment as RTO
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

        # 6. Opt customer out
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
