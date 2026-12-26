
import uuid
import logging

from app.agents.conversation_agent import ConversationAgent
from app.services.tms_client import TMSClient
from app.models.agent_decision import ActionType


logger = logging.getLogger(__name__)


class ConversationService:

    def __init__(self, tms_client: TMSClient):
        self.agent = ConversationAgent()
        self.tms_client = tms_client

    def _execute_tms_operation(self, operation, failure_message):
        """
        Execute a TMS operation and report whether it succeeded.
        """

        try:
            result = operation()

            if result is None:
                raise RuntimeError("TMS returned an empty response")

            return True, result

        except Exception:
            logger.exception("TMS operation failed")
            return False, None

    def process_message(self, awb: str, message: str):
        """
        Process a customer message and coordinate
        any required TMS operation.
        """

        decision = self.agent.process_message(message)

        # 1. Check pincode serviceability
        if decision.action == ActionType.CHECK_SERVICEABILITY:

            try:
                result = self.tms_client.check_pincode_serviceability(
                    decision.pincode
                )

                if "serviceable" not in result:
                    raise ValueError("Missing serviceability result")

                if result["serviceable"] is True:
                    decision = self.agent.process_message("serviceable")

                elif result["serviceable"] is False:
                    decision = self.agent.process_message("unserviceable")

                else:
                    raise ValueError("Invalid serviceability result")

            except Exception:
                logger.exception("Pincode serviceability check failed")

                decision.response = (
                    "Sorry, I'm unable to verify this pincode right now. "
                    "Please try again shortly or contact our support team."
                )
                return decision

        # 2. Update address after customer confirmation
        if decision.action == ActionType.ADDRESS_UPDATE:

            success, _ = self._execute_tms_operation(
                lambda: self.tms_client.update_address(
                    awb=awb,
                    line1=decision.line1,
                    landmark=decision.landmark,
                    city=decision.city,
                    pincode=decision.pincode,
                    idempotency_key=f"address-{awb}-{uuid.uuid4()}"
                ),
                "address update"
            )

            if not success:
                decision.response = (
                    "Sorry, we couldn't update your delivery address "
                    "right now. Please try again or contact our support team."
                )

        # 3. Schedule a delivery reattempt
        elif decision.action == ActionType.REATTEMPT:

            if not decision.date or not decision.slot:
                decision.response = (
                    "Please confirm your preferred delivery date and time slot."
                )
                return decision

            success, _ = self._execute_tms_operation(
                lambda: self.tms_client.reattempt_shipment(
                    awb=awb,
                    date=decision.date,
                    slot=decision.slot,
                    note="Customer requested delivery reattempt",
                    idempotency_key=f"reattempt-{awb}-{uuid.uuid4()}"
                ),
                "delivery reattempt"
            )

            if not success:
                decision.response = (
                    "Sorry, we couldn't schedule your delivery reattempt "
                    "right now. Please try again or contact our support team."
                )

        # 4. Convert COD to prepaid
        elif decision.action == ActionType.PREPAID:

            success, _ = self._execute_tms_operation(
                lambda: self.tms_client.convert_to_prepaid(
                    awb=awb,
                    idempotency_key=f"prepaid-{awb}-{uuid.uuid4()}"
                ),
                "prepaid conversion"
            )

            if not success:
                decision.response = (
                    "Sorry, we couldn't process the payment-mode change "
                    "right now. Please try again later."
                )

        # 5. Mark shipment as RTO
        elif decision.action == ActionType.RTO:

            success, _ = self._execute_tms_operation(
                lambda: self.tms_client.mark_rto(
                    awb=awb,
                    reason="Customer refused delivery",
                    idempotency_key=f"rto-{awb}-{uuid.uuid4()}"
                ),
                "RTO request"
            )

            if not success:
                decision.response = (
                    "We've recorded your request. Our support team "
                    "will assist you with the next steps."
                )

        # 6. Opt customer out
        elif decision.action == ActionType.OPT_OUT:

            success, _ = self._execute_tms_operation(
                lambda: self.tms_client.opt_out_customer(
                    awb=awb,
                    idempotency_key=f"optout-{awb}-{uuid.uuid4()}"
                ),
                "customer opt-out"
            )

            if not success:
                decision.response = (
                    "Sorry, we couldn't complete your request right now. "
                    "Please contact our support team to confirm your opt-out."
                )

        return decision
