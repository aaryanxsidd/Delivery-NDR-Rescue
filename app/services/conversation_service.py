
from app.agents.conversation_agent import ConversationAgent
from app.services.tms_client import TMSClient
from app.models.agent_decision import ActionType


class ConversationService:

    def __init__(self, tms_client: TMSClient):
        self.agent = ConversationAgent()
        self.tms_client = tms_client

    def process_message(self, awb: str, message: str):
        """
        Process a customer message and coordinate
        any required TMS operation.
        """

        decision = self.agent.process_message(message)

        # 1. Check pincode serviceability
        if decision.action == ActionType.CHECK_SERVICEABILITY:

            result = self.tms_client.check_pincode_serviceability(
                decision.pincode
            )

            is_serviceable = result.get("serviceable", False)

            if is_serviceable:
                decision = self.agent.process_message("serviceable")
            else:
                decision = self.agent.process_message("unserviceable")

        # 2. Update address after customer confirmation
        if decision.action == ActionType.ADDRESS_UPDATE:

            result = self.tms_client.update_address(
                awb=awb,
                line1=decision.line1,
                landmark=decision.landmark,
                city=decision.city,
                pincode=decision.pincode,
                idempotency_key=f"address-{awb}"
            )

        # 3. Schedule a delivery reattempt
        elif decision.action == ActionType.REATTEMPT:

            if decision.date and decision.slot:
                result = self.tms_client.reattempt_shipment(
                    awb=awb,
                    date=decision.date,
                    slot=decision.slot,
                    note="Customer requested delivery reattempt",
                    idempotency_key=f"reattempt-{awb}"
                )

        # 4. Convert COD to prepaid
        elif decision.action == ActionType.PREPAID:

            result = self.tms_client.convert_to_prepaid(
                awb=awb,
                idempotency_key=f"prepaid-{awb}"
            )

        # 5. Mark shipment as RTO
        elif decision.action == ActionType.RTO:

            result = self.tms_client.mark_rto(
                awb=awb,
                reason="Customer refused delivery",
                idempotency_key=f"rto-{awb}"
            )

        # 6. Opt customer out
        elif decision.action == ActionType.OPT_OUT:

            result = self.tms_client.opt_out_customer(
                awb=awb,
                idempotency_key=f"optout-{awb}"
            )

        return decision
