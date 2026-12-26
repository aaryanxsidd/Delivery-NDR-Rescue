
import uuid

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.config import settings
from app.services.tms_client import TMSClient
from app.services.conversation_service import ConversationService
from app.models.agent_decision import ActionType


router = APIRouter(prefix="/api/eval", tags=["Conversations"])

# Temporary in-memory storage
conversations = {}

# AWBs belonging to customers who have opted out.
# This must eventually be stored in a persistent database.
opted_out_awbs = set()


class CreateConversationRequest(BaseModel):
    awb: str
    tms_api_key: str


class MessageRequest(BaseModel):
    text: str


def create_conversation_service(api_key: str):
    """Create a TMS client and conversation service."""
    client = TMSClient(
        base_url=settings.TMS_BASE_URL,
        api_key=api_key
    )
    return ConversationService(client)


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

    # Do not start a conversation for an opted-out shipment.
    if awb in opted_out_awbs:
        raise HTTPException(
            status_code=403,
            detail="Customer has opted out of messaging"
        )

    conversation_id = str(uuid.uuid4())

    service = create_conversation_service(request.tms_api_key)

    conversations[conversation_id] = {
        "awb": awb,
        "service": service
    }

    return {
        "conversation_id": conversation_id,
        "messages": [
            {
                "text": (
                    "Hello! I'm Dellivery's delivery assistant. "
                    "I can help resolve your delivery issue."
                )
            }
        ]
    }


@router.post("/conversations/{conversation_id}/messages")
def send_message(
    conversation_id: str,
    request: MessageRequest
):

    conversation = conversations.get(conversation_id)

    if not conversation:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found"
        )

    if not request.text.strip():
        raise HTTPException(
            status_code=400,
            detail="Message cannot be empty"
        )

    awb = conversation["awb"]

    # Suppress all further responses after opt-out.
    if awb in opted_out_awbs:
        return {"messages": []}

    service = conversation["service"]

    try:
        decision = service.process_message(
            awb=awb,
            message=request.text
        )

        # Immediately suppress further messages when STOP is detected.
        if decision.action == ActionType.OPT_OUT:
            opted_out_awbs.add(awb)

            # Do not send a confirmation that could falsely imply
            # that the TMS opt-out operation succeeded.
            return {"messages": []}

        return {
            "messages": [
                {
                    "text": decision.response
                }
            ]
        }

    except Exception:
        raise HTTPException(
            status_code=502,
            detail="Unable to process the delivery request"
        )
