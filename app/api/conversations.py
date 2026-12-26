
import uuid
import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app import database
from app.config import settings
from app.models.agent_decision import ActionType
from app.services.tms_client import TMSClient
from app.services.conversation_service import ConversationService


logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/eval", tags=["Conversations"])

active_services = {}


class CreateConversationRequest(BaseModel):
    awb: str
    tms_api_key: str


class MessageRequest(BaseModel):
    text: str
    tms_api_key: str | None = None


def create_conversation_service(api_key: str):
    """Create a TMS client and conversation service."""

    client = TMSClient(
        base_url=settings.TMS_BASE_URL,
        api_key=api_key
    )

    return ConversationService(client)


def restore_conversation_service(
    conversation_id: str,
    api_key: str
):
    """Restore agent and pending reattempt state from SQLite."""

    service = create_conversation_service(api_key)

    # Attach conversation ID for pending reattempt persistence.
    service.conversation_id = conversation_id

    # Restore pending reattempt from SQLite.
    if hasattr(service, "_restore_pending_reattempt"):
        service._restore_pending_reattempt()

    conversation = database.get_conversation(conversation_id)

    if conversation:
        service.agent.state = conversation["agent_state"]
        service.agent.address = conversation["agent_address"]

    active_services[conversation_id] = service

    return service


@router.post("/conversations")
def create_conversation(request: CreateConversationRequest):

    awb = request.awb.strip()

    if not awb:
        raise HTTPException(
            status_code=400,
            detail="AWB cannot be empty"
        )

    if not request.tms_api_key.strip():
        raise HTTPException(
            status_code=400,
            detail="TMS API key cannot be empty"
        )

    if database.is_opted_out(awb):
        raise HTTPException(
            status_code=403,
            detail="Customer has opted out of messaging"
        )

    conversation_id = str(uuid.uuid4())

    greeting = (
        "Hello! I'm Dellivery's delivery assistant. "
        "I can help resolve your delivery issue."
    )

    try:
        service = create_conversation_service(request.tms_api_key)

        # Attach ID after creation to preserve the helper interface.
        service.conversation_id = conversation_id

        database.create_conversation(
            conversation_id=conversation_id,
            awb=awb
        )

        database.save_message(
            conversation_id=conversation_id,
            sender="assistant",
            message_text=greeting
        )

        active_services[conversation_id] = service

    except Exception:
        logger.exception("Unable to create conversation")

        raise HTTPException(
            status_code=500,
            detail="Unable to create conversation"
        )

    return {
        "conversation_id": conversation_id,
        "messages": [{"text": greeting}]
    }


@router.post("/conversations/{conversation_id}/messages")
def send_message(
    conversation_id: str,
    request: MessageRequest
):

    message = request.text.strip()

    if not message:
        raise HTTPException(
            status_code=400,
            detail="Message cannot be empty"
        )

    conversation = database.get_conversation(conversation_id)

    if not conversation:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found"
        )

    awb = conversation["awb"]

    # Respect customer opt-out before processing any message.
    if database.is_opted_out(awb):
        return {"messages": []}

    # Save incoming customer message.
    database.save_message(
        conversation_id=conversation_id,
        sender="customer",
        message_text=message
    )

    # Human takeover: do not invoke or restore the AI agent.
    if conversation["human_takeover"]:
        return {
            "messages": [],
            "human_takeover": True,
            "message": (
                "Your message has been received by our support team."
            )
        }

    service = active_services.get(conversation_id)

    if service is None:

        api_key = request.tms_api_key or settings.TMS_API_KEY

        if not api_key:
            raise HTTPException(
                status_code=503,
                detail=(
                    "Conversation session has expired. "
                    "A TMS API key is required to resume."
                )
            )

        try:
            service = restore_conversation_service(
                conversation_id=conversation_id,
                api_key=api_key
            )

        except Exception:
            logger.exception("Unable to restore conversation")

            raise HTTPException(
                status_code=503,
                detail="Unable to restore conversation"
            )

    try:
        decision = service.process_message(
            awb=awb,
            message=message
        )

        if decision.action == ActionType.OPT_OUT:

            database.add_opt_out(awb)
            database.clear_pending_reattempt(conversation_id)

            active_services.pop(conversation_id, None)

            return {"messages": []}

        database.update_agent_state(
            conversation_id=conversation_id,
            agent_state=service.agent.state,
            agent_address=service.agent.address
        )

        database.save_message(
            conversation_id=conversation_id,
            sender="assistant",
            message_text=decision.response
        )

        return {
            "messages": [
                {"text": decision.response}
            ]
        }

    except Exception:
        logger.exception("Unable to process conversation message")

        raise HTTPException(
            status_code=502,
            detail="Unable to process the delivery request"
        )
