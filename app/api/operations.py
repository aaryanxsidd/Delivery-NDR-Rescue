
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app import database


router = APIRouter(
    prefix="/api/ops",
    tags=["Operations Dashboard"]
)


class OperatorMessageRequest(BaseModel):
    text: str = Field(min_length=1, max_length=5000)


class ResolutionStatusRequest(BaseModel):
    status: str


@router.get("/conversations")
def list_ops_conversations(
    status: str | None = None,
    search: str | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0)
):
    """List conversations for the operations dashboard."""

    allowed_statuses = {
        "open",
        "awaiting_action",
        "resolved"
    }

    if status and status not in allowed_statuses:
        raise HTTPException(
            status_code=400,
            detail="Invalid conversation status"
        )

    conversations = database.list_conversations(
        status=status,
        search=search,
        limit=limit,
        offset=offset
    )

    return {
        "count": len(conversations),
        "conversations": conversations
    }


@router.get("/conversations/{conversation_id}")
def get_ops_conversation(conversation_id: str):
    """Retrieve conversation details and complete message history."""

    conversation = database.get_conversation(conversation_id)

    if not conversation:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found"
        )

    messages = database.get_messages(conversation_id)

    return {
        "conversation": conversation,
        "messages": messages
    }


@router.get("/metrics")
def get_ops_metrics():
    """Return local operational metrics."""

    return database.get_dashboard_metrics()


@router.post("/conversations/{conversation_id}/takeover")
def take_over_conversation(conversation_id: str):
    """Enable human takeover for a conversation."""

    updated = database.set_human_takeover(
        conversation_id,
        True
    )

    if not updated:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found"
        )

    return {
        "conversation_id": conversation_id,
        "human_takeover": True,
        "message": "Human takeover enabled"
    }


@router.post("/conversations/{conversation_id}/release")
def release_conversation(conversation_id: str):
    """Release a conversation back to the automated agent."""

    updated = database.set_human_takeover(
        conversation_id,
        False
    )

    if not updated:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found"
        )

    return {
        "conversation_id": conversation_id,
        "human_takeover": False,
        "message": "Conversation released to the automated agent"
    }


@router.post("/conversations/{conversation_id}/messages")
def send_operator_message(
    conversation_id: str,
    request: OperatorMessageRequest
):
    """Save an operator message in the conversation history."""

    conversation = database.get_conversation(conversation_id)

    if not conversation:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found"
        )

    if not conversation["human_takeover"]:
        raise HTTPException(
            status_code=409,
            detail="Enable human takeover before sending an operator message"
        )

    message = request.text.strip()

    if not message:
        raise HTTPException(
            status_code=400,
            detail="Message cannot be empty"
        )

    database.save_message(
        conversation_id=conversation_id,
        sender="operator",
        message_text=message
    )

    return {
        "conversation_id": conversation_id,
        "sender": "operator",
        "text": message
    }


@router.patch("/conversations/{conversation_id}/status")
def update_conversation_status(
    conversation_id: str,
    request: ResolutionStatusRequest
):
    """Update the operational status of a conversation."""

    try:
        updated = database.update_resolution_status(
            conversation_id,
            request.status
        )
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Invalid status. Use open, awaiting_action or resolved."
        )

    if not updated:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found"
        )

    return {
        "conversation_id": conversation_id,
        "resolution_status": request.status
    }
