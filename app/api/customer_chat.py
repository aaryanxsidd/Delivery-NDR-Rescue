import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from datetime import date, datetime, timezone

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field

from app import database
from app.agents.conversation_agent import SUPPORTED_LANGUAGES
from app.api.conversations import (
    _acquire_conversation_lock,
    _build_opening_greeting,
    create_conversation_service,
    restore_conversation_service,
)
from app.config import settings
from app.models.agent_decision import ActionType
from app.services import reminder_service
from app.services.brand_policy import get_brand_policy, load_brand_policies, resolve_brand_language

router = APIRouter(prefix="/api/chat", tags=["Customer Chat"])

_DEV_CHAT_SECRET = secrets.token_bytes(32)


def _chat_signing_key() -> bytes:
    secret = settings.OPS_SESSION_SECRET
    if secret:
        return hashlib.sha256(f"customer-chat:{secret}".encode("utf-8")).digest()
    if settings.REQUIRE_PRODUCTION_CONFIG:
        raise RuntimeError("OPS_SESSION_SECRET is required for customer chat tokens.")
    return _DEV_CHAT_SECRET


def create_customer_chat_token(conversation_id: str, ttl_seconds: int = 86400) -> str:
    """Create an HMAC-SHA256 signed, expiring token scoped to a single conversation_id."""
    payload = {
        "cid": conversation_id,
        "scope": "customer_chat",
        "exp": int(time.time()) + ttl_seconds,
    }
    payload_b64 = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":")).encode("utf-8")
    ).decode("ascii")
    sig = hmac.new(
        _chat_signing_key(), payload_b64.encode("ascii"), hashlib.sha256
    ).hexdigest()
    return f"{payload_b64}.{sig}"


def verify_customer_chat_token(token: str) -> str:
    """Verify customer chat token and return its bound conversation_id."""
    if not token or "." not in token:
        raise HTTPException(status_code=401, detail="Invalid or missing customer chat token.")
    payload_b64, sig = token.split(".", 1)
    expected_sig = hmac.new(
        _chat_signing_key(), payload_b64.encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        raise HTTPException(status_code=401, detail="Invalid customer chat token.")
    try:
        payload = json.loads(base64.urlsafe_b64decode(payload_b64.encode("ascii")))
    except Exception:
        raise HTTPException(status_code=401, detail="Malformed customer chat token.")
    if payload.get("scope") != "customer_chat":
        raise HTTPException(status_code=401, detail="Invalid token scope.")
    if int(payload.get("exp", 0)) < int(time.time()):
        raise HTTPException(status_code=401, detail="Customer chat link has expired.")
    cid = payload.get("cid")
    if not cid or not isinstance(cid, str):
        raise HTTPException(status_code=401, detail="Invalid conversation token.")
    return cid


def _extract_customer_token(
    authorization: str | None = Header(default=None),
    token: str | None = Query(default=None),
) -> str:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization.split(" ", 1)[1].strip()
    if token:
        return token.strip()
    raise HTTPException(status_code=401, detail="Customer chat token is required.")


def _mask_awb(awb: str) -> str:
    if len(awb) <= 4:
        return "*" * len(awb)
    return ("*" * (len(awb) - 4)) + awb[-4:]


class _SyntheticDemoTMS:
    """Offline synthetic TMS stub for local customer-chat demo mode (never calls live TMS)."""

    def check_pincode_serviceability(self, pincode: str) -> dict:
        if pincode in {"110001", "560001", "400001", "751001", "600001"}:
            return {"pincode": pincode, "valid": True, "serviceable": True}
        if pincode == "999999":
            return {"pincode": pincode, "valid": True, "serviceable": False}
        return {"pincode": pincode, "valid": True, "serviceable": True}

    def reattempt_shipment(self, awb: str, date: str, slot: str, note: str, idempotency_key: str | None = None):
        return {"status": "REATTEMPT_SCHEDULED", "awb": awb, "date": date, "slot": slot}

    def update_address(self, awb: str, line1: str, landmark: str, city: str, pincode: str, idempotency_key: str | None = None):
        return {"status": "ADDRESS_UPDATED", "awb": awb, "pincode": pincode}

    def convert_to_prepaid(self, awb: str, idempotency_key: str | None = None):
        return {"status": "PREPAID_PENDING", "awb": awb, "payment_link": "https://demo.invalid/pay"}

    def mark_rto(self, awb: str, reason: str, idempotency_key: str | None = None):
        return {"status": "RTO_INITIATED", "awb": awb, "reason": reason}

    def opt_out_customer(self, awb: str, idempotency_key: str | None = None):
        return {"status": "OPTED_OUT", "awb": awb}

    def verify_write_outcome(self, awb: str, operation: str, expected: dict) -> bool:
        return True


class CustomerMessageRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class DemoStartRequest(BaseModel):
    reason_code: str = "CUSTOMER_NOT_REACHABLE"
    language: str = "en"
    brand: str = "Wakefit"


def _build_session_payload(conversation_id: str) -> dict:
    convo = database.get_conversation(conversation_id)
    if not convo:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    awb = convo["awb"]
    brand_name = convo.get("brand") or database.get_brand_for_awb(awb)
    overrides = load_brand_policies(settings.BRAND_POLICIES_JSON)
    policy = get_brand_policy(brand_name, overrides=overrides)
    messages = database.get_messages(conversation_id)
    return {
        "conversation_id": conversation_id,
        "awb_masked": _mask_awb(awb),
        "brand_display_name": policy.display_name,
        "brand_tone": policy.tone,
        "language": convo.get("language") or "en",
        "resolution_status": convo.get("resolution_status") or "open",
        "human_takeover": bool(convo.get("human_takeover")),
        "opted_out": database.is_opted_out(awb),
        "messages": [
            {
                "id": m.get("id", idx + 1),
                "sender": m["sender"],
                "text": m["message_text"],
                "created_at": m["created_at"],
            }
            for idx, m in enumerate(messages)
        ],
    }


@router.get("/demo/status")
def demo_status():
    return {"demo_enabled": bool(settings.ENABLE_DEMO_CHAT)}


@router.post("/demo/start")
def start_demo_chat(request: DemoStartRequest):
    """Create a synthetic local demo chat session without touching real TMS data."""
    if not settings.ENABLE_DEMO_CHAT:
        raise HTTPException(status_code=404, detail="Not Found")

    valid_reasons = {
        "CUSTOMER_NOT_REACHABLE",
        "ADDRESS_ISSUE",
        "FUTURE_DELIVERY_REQUESTED",
        "COD_NOT_READY",
        "CUSTOMER_REFUSED",
    }
    reason = request.reason_code if request.reason_code in valid_reasons else "CUSTOMER_NOT_REACHABLE"
    lang = request.language if request.language in SUPPORTED_LANGUAGES else "en"
    brand = (request.brand or "Wakefit").strip()

    overrides = load_brand_policies(settings.BRAND_POLICIES_JSON)
    lang = resolve_brand_language(brand, lang, overrides=overrides)

    cid = f"demo-{uuid.uuid4().hex[:12]}"
    awb = f"AWB-DEMO-{uuid.uuid4().hex[:6].upper()}"

    greeting, final_lang = _build_opening_greeting(
        shipment={"awb": awb, "brand": brand},
        ndr_record={"reason_code": reason, "preferred_language": lang},
    )
    database.create_conversation(cid, awb, brand=brand)
    initial_state = "collect_address" if reason == "ADDRESS_ISSUE" else "idle"
    database.update_agent_state(
        conversation_id=cid,
        agent_state=initial_state,
        agent_address={"line1": None, "landmark": None, "city": None, "pincode": None},
        language=final_lang,
    )
    database.save_message(cid, "assistant", greeting)
    database.add_shipment_event(
        awb=awb,
        event_type="demo_conversation_started",
        actor="system",
        detail=f"Local synthetic demo started ({reason}, {final_lang})",
    )

    token = create_customer_chat_token(cid)
    session_data = _build_session_payload(cid)
    session_data["token"] = token
    return session_data


@router.get("/session")
def get_customer_session(
    authorization: str | None = Header(default=None),
    token: str | None = Query(default=None),
):
    raw_token = _extract_customer_token(authorization=authorization, token=token)
    cid = verify_customer_chat_token(raw_token)
    return _build_session_payload(cid)


@router.post("/messages")
def send_customer_message(
    request: CustomerMessageRequest,
    authorization: str | None = Header(default=None),
    token: str | None = Query(default=None),
):
    raw_token = _extract_customer_token(authorization=authorization, token=token)
    cid = verify_customer_chat_token(raw_token)
    text = request.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Message text cannot be empty.")

    with _acquire_conversation_lock(cid):
        convo = database.get_conversation(cid)
        if not convo:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        awb = convo["awb"]

        if database.is_opted_out(awb):
            raise HTTPException(
                status_code=403,
                detail="This conversation is closed because you opted out.",
            )

        if convo.get("human_takeover"):
            database.save_message(cid, "customer", text)
            database.update_resolution_status(cid, "awaiting_action")
            return _build_session_payload(cid)

        # Use offline synthetic TMS stub for demo conversations; real ConversationService otherwise.
        if cid.startswith("demo-"):
            from app.services.conversation_service import ConversationService
            service = ConversationService(
                _SyntheticDemoTMS(),
                conversation_id=cid,
                brand=convo.get("brand"),
            )
            agent_state = convo.get("agent_state") or "idle"
            if agent_state:
                service.agent.state = agent_state
            if convo.get("agent_address"):
                service.agent.address = convo["agent_address"]
            if convo.get("language"):
                service.agent.language = convo["language"]
            if convo.get("reattempt_date"):
                try:
                    service.agent.reattempt_date = date.fromisoformat(
                        str(convo["reattempt_date"])
                    )
                except ValueError:
                    service.agent.reattempt_date = None
            if convo.get("reattempt_slot"):
                service.agent.reattempt_slot = convo["reattempt_slot"]
        else:
            service = restore_conversation_service(cid)
            if not service:
                raise HTTPException(status_code=503, detail="Conversation service unavailable.")

        database.save_message(cid, "customer", text)
        database.cancel_reminder(cid)

        decision = service.process_message(awb, text)

        if hasattr(service, "agent"):
            reattempt_date = getattr(service.agent, "reattempt_date", None)
            database.update_agent_state(
                conversation_id=cid,
                agent_state=service.agent.state,
                agent_address=service.agent.address,
                language=service.agent.language,
                reattempt_date=(
                    reattempt_date.isoformat()
                    if hasattr(reattempt_date, "isoformat")
                    else reattempt_date
                ),
                reattempt_slot=getattr(service.agent, "reattempt_slot", None),
            )

        if service.last_tms_write_failed:
            database.update_resolution_status(cid, "awaiting_action")
        elif decision.action == ActionType.OPT_OUT:
            database.add_opt_out(awb)
            database.update_agent_state(
                conversation_id=cid,
                agent_state="idle",
                agent_address={
                    "line1": None,
                    "landmark": None,
                    "city": None,
                    "pincode": None,
                },
                language=decision.language,
            )
            database.save_message(cid, "assistant", decision.response)
            database.update_resolution_status(cid, "resolved")
            return _build_session_payload(cid)

        if decision.response:
            database.save_message(cid, "assistant", decision.response)

        if not service.last_tms_write_failed:
            if decision.action in {
                ActionType.ADDRESS_UPDATE,
                ActionType.PREPAID,
                ActionType.RTO,
                ActionType.CLOSE_POLITELY,
            }:
                database.update_resolution_status(cid, "resolved")
            elif (
                decision.action == ActionType.REATTEMPT
                and getattr(service, "pending_reattempt", None) is None
                and getattr(decision, "date", None)
                and getattr(decision, "slot", None)
            ):
                database.update_resolution_status(cid, "resolved")
            elif decision.action in {ActionType.REDIRECT, ActionType.NO_PROMISE}:
                database.update_resolution_status(cid, "awaiting_action")

        return _build_session_payload(cid)
