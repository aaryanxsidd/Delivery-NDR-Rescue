
import hashlib
import os
import uuid
import logging
import threading
import time
from collections import deque
from contextlib import contextmanager
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app import database
from app.config import settings
from app.models.agent_decision import ActionType
from app.services.tms_client import TMSClient
from app.services.conversation_service import ConversationService
from app.services import reminder_service
from app.agents.conversation_agent import SUPPORTED_LANGUAGES
from app.services.brand_policy import load_brand_policies, resolve_brand_language


OPENING_GREETINGS = {
    "ADDRESS_ISSUE": {
        "en": "Hello! We could not deliver your shipment due to an address issue. Please share your complete address, landmark, and six-digit pincode.",
        "hi": "नमस्ते! पते की समस्या के कारण आपका शिपमेंट डिलीवर नहीं हो सका। कृपया अपना पूरा पता, लैंडमार्क और छह अंकों का पिनकोड साझा करें।",
        "hinglish": "Namaste! Address issue ke kaaran aapka shipment deliver nahi ho paaya. Kripya apna poora address, landmark aur 6-digit pincode share karein.",
        "ta": "வணக்கம்! முகவரி சிக்கல் காரணமாக உங்கள் பார்சலை டெலிவரி செய்ய முடியவில்லை. முழுமையான முகவரி, அடையாளம் மற்றும் ஆறு இலக்க பின்கோடைப் பகிரவும்.",
    },
    "CUSTOMER_NOT_REACHABLE": {
        "en": "Hello! Our delivery partner could not reach you. Which date (today to next 3 days, excluding Sunday) and slot (morning, afternoon, evening) works for a reattempt?",
        "hi": "नमस्ते! हमारे डिलीवरी पार्टनर आपसे संपर्क नहीं कर पाए। पुनः प्रयास के लिए कौन-सी तारीख (आज से अगले 3 दिन, रविवार छोड़कर) और समय (सुबह, दोपहर, शाम) उपयुक्त रहेगा?",
        "hinglish": "Namaste! Hamare delivery partner aapse contact nahi kar paaye. Reattempt ke liye kaun-si date (aaj se agle 3 din, Sunday chhodkar) aur slot (subah, dopahar, shaam) sahi rahega?",
        "ta": "வணக்கம்! எங்கள் டெலிவரி கூட்டாளர் உங்களைத் தொடர்பு கொள்ள முடியவில்லை. மறு டெலிவரிக்கு எந்த தேதி (ஞாயிறு தவிர்த்து அடுத்த 3 நாட்கள்) மற்றும் நேரம் (காலை, மதியம், மாலை) வசதியாக இருக்கும்?",
    },
    "COD_NOT_READY": {
        "en": "Hello! Your COD delivery could not be completed as cash was not ready. Would you like to switch to prepaid online payment or reschedule delivery?",
        "hi": "नमस्ते! नकद तैयार न होने के कारण आपकी COD डिलीवरी पूरी नहीं हो सकी। क्या आप ऑनलाइन प्रीपेड भुगतान पर स्विच करना चाहेंगे या डिलीवरी रीशेड्यूल करना चाहेंगे?",
        "hinglish": "Namaste! Cash ready na hone ke kaaran aapki COD delivery nahi ho paayi. Kya aap online prepaid payment par switch karna chahenge ya delivery reschedule karein?",
        "ta": "வணக்கம்! பணம் தயாராக இல்லாததால் உங்கள் COD டெலிவரி முடியவில்லை. ஆன்லைன் prepaid கட்டணத்திற்கு மாற்ற விரும்புகிறீர்களா அல்லது மறு டெலிவரி செய்யலாமா?",
    },
    "CUSTOMER_REFUSED": {
        "en": "Hello! Our delivery partner noted that delivery was refused. Please confirm if you still want this order or would like to cancel it.",
        "hi": "नमस्ते! हमारे डिलीवरी पार्टनर ने सूचित किया कि डिलीवरी अस्वीकार की गई थी। कृपया पुष्टि करें कि क्या आप यह ऑर्डर चाहते हैं या रद्द करना चाहते हैं।",
        "hinglish": "Namaste! Hamare delivery partner ke mutabik delivery refuse hui thi. Kripya confirm karein ki aapko yeh order chahiye ya cancel karna hai.",
        "ta": "வணக்கம்! டெலிவரி மறுக்கப்பட்டதாகத் தெரிவிக்கப்பட்டது. இந்த ஆர்டர் வேண்டுமா அல்லது ரத்து செய்ய விரும்புகிறீர்களா என்பதை உறுதிப்படுத்தவும்.",
    },
    "FUTURE_DELIVERY_REQUESTED": {
        "en": "Hello! We noted your request for a future delivery date. Please share your preferred date (today to next 3 days, excluding Sunday) and time slot (morning, afternoon, or evening).",
        "hi": "नमस्ते! हमने भविष्य की डिलीवरी तारीख के लिए आपका अनुरोध नोट किया है। कृपया अपनी पसंदीदा तारीख (आज से अगले 3 दिन, रविवार छोड़कर) और समय (सुबह, दोपहर, या शाम) साझा करें।",
        "hinglish": "Namaste! Humne future delivery date ke liye aapka request note kiya hai. Kripya apni preferred date (aaj se agle 3 din, Sunday chhodkar) aur time slot (subah, dopahar, ya shaam) share karein.",
        "ta": "வணக்கம்! எதிர்கால டெலிவரி தேதிக்கான உங்கள் கோரிக்கையைப் பதிவு செய்துள்ளோம். விரும்பிய தேதி (ஞாயிறு தவிர்த்து அடுத்த 3 நாட்கள்) மற்றும் நேரம் (காலை, மதியம், அல்லது மாலை) பகிரவும்.",
    },
    "DEFAULT": {
        "en": "Hello! I'm Dellivery's delivery assistant. I can help resolve your delivery issue.",
        "hi": "नमस्ते! मैं Dellivery का डिलीवरी असिस्टेंट हूँ। मैं आपकी डिलीवरी समस्या हल करने में मदद कर सकता हूँ।",
        "hinglish": "Namaste! Main Dellivery ka delivery assistant hoon. Main aapki delivery problem solve karne mein madad kar sakta hoon.",
        "ta": "வணக்கம்! நான் Dellivery-யின் டெலிவரி உதவியாளர். உங்கள் டெலிவரி சிக்கலைத் தீர்க்க உதவ முடியும்.",
    },
}


def _build_opening_greeting(
    shipment: dict | None,
    ndr_record: dict | None = None,
) -> tuple[str, str]:
    """Select localized opening message from NDR context (preferred) and/or shipment."""
    ndr = ndr_record if isinstance(ndr_record, dict) else {}
    shp = shipment if isinstance(shipment, dict) else {}

    ndr_customer = ndr.get("customer") or {}
    shp_customer = shp.get("customer") or {}

    raw_lang = (
        ndr.get("preferred_language")
        or ndr_customer.get("preferred_language")
        or shp_customer.get("preferred_language")
        or shp.get("preferred_language")
        or "en"
    )
    lang = raw_lang if raw_lang in SUPPORTED_LANGUAGES else "en"

    reason = ndr.get("reason_code") or shp.get("reason_code") or "DEFAULT"
    templates = OPENING_GREETINGS.get(reason, OPENING_GREETINGS["DEFAULT"])
    return templates.get(lang, templates["en"]), lang


logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/eval", tags=["Conversations"])

active_services = {}
_conversation_locks: dict[str, threading.Lock] = {}
_conversation_locks_guard = threading.Lock()


def _get_conversation_lock(conversation_id: str) -> threading.Lock:
    """Return a per-conversation in-process lock to serialize concurrent messages."""
    with _conversation_locks_guard:
        lock = _conversation_locks.get(conversation_id)
        if lock is None:
            lock = threading.Lock()
            _conversation_locks[conversation_id] = lock
        return lock


@contextmanager
def _acquire_conversation_lock(conversation_id: str):
    """Serialize concurrent turns both in-process and via durable DB conversation lease."""
    lock = _get_conversation_lock(conversation_id)
    owner_id = f"conv-{uuid.uuid4().hex[:12]}"
    db_locked = False
    with lock:
        deadline = time.monotonic() + 10.0
        while True:
            try:
                if database.acquire_conversation_lock_db(conversation_id, owner_id, ttl_seconds=30):
                    db_locked = True
                    break
            except Exception:
                # Fallback to local lock when DB is not initialized in unit tests.
                break
            if time.monotonic() >= deadline:
                raise HTTPException(
                    status_code=409,
                    detail="Another message for this conversation is currently being processed.",
                )
            time.sleep(0.02)
        try:
            yield
        finally:
            if db_locked:
                try:
                    database.release_conversation_lock_db(conversation_id, owner_id)
                except Exception:
                    pass


_EVAL_RATE_MAX = 120
_EVAL_RATE_WINDOW = 60
_eval_rate_buckets: dict[str, deque[float]] = {}
_eval_rate_lock = threading.Lock()


def _check_eval_rate_limit(request: Request):
    """Protect public /api/eval/* endpoints against abuse without blocking judge suites."""
    ip = request.client.host if (request.client and request.client.host) else "unknown"
    client_key = hashlib.sha256(ip.encode("utf-8")).hexdigest()[:16]
    try:
        allowed = database.check_and_record_eval_rate_limit(
            client_key,
            max_requests=_EVAL_RATE_MAX,
            window_seconds=_EVAL_RATE_WINDOW,
        )
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail="Evaluation rate limit exceeded. Please retry shortly.",
            )
        return
    except HTTPException:
        raise
    except Exception:
        if settings.REQUIRE_PRODUCTION_CONFIG or os.getenv("VERCEL") == "1":
            logger.warning("Shared evaluation rate limiter unavailable in production")
            raise HTTPException(
                status_code=503,
                detail="Evaluation rate limiting service temporarily unavailable.",
            )
        # Isolated fallback for local development/test only when DB is uninitialized.
        logger.debug("Using local in-memory eval rate limiter fallback")

    now = time.monotonic()
    with _eval_rate_lock:
        bucket = _eval_rate_buckets.setdefault(client_key, deque())
        while bucket and now - bucket[0] >= _EVAL_RATE_WINDOW:
            bucket.popleft()
        if len(bucket) >= _EVAL_RATE_MAX:
            raise HTTPException(
                status_code=429,
                detail="Evaluation rate limit exceeded. Please retry shortly.",
            )
        bucket.append(now)


class CreateConversationRequest(BaseModel):
    awb: str = Field(max_length=64)
    tms_api_key: str = Field(max_length=256)


class MessageRequest(BaseModel):
    text: str = Field(max_length=2000)
    tms_api_key: str | None = Field(default=None, max_length=256)


def create_conversation_service(api_key: str):
    """Create a TMS client and conversation service."""

    client = TMSClient(
        base_url=settings.TMS_BASE_URL,
        api_key=api_key
    )

    return ConversationService(client)


def restore_conversation_service(
    conversation_id: str,
    api_key: str | None = None
):
    """Restore agent and pending reattempt state from SQLite."""

    effective_key = (
        api_key
        or database.get_conversation_tms_key(conversation_id)
        or settings.TMS_API_KEY
    )
    if not effective_key:
        raise ValueError("Missing TMS API key for conversation restoration")

    service = create_conversation_service(effective_key)

    # Attach conversation ID for pending reattempt persistence.
    service.conversation_id = conversation_id

    # Restore pending reattempt from SQLite.
    if hasattr(service, "_restore_pending_reattempt"):
        service._restore_pending_reattempt()

    conversation = database.get_conversation(conversation_id)

    if conversation:
        service.agent.state = conversation["agent_state"]
        service.agent.address = conversation["agent_address"]
        service.agent.language = conversation.get("language") or "en"

        raw_date = conversation.get("reattempt_date")
        if raw_date:
            try:
                service.agent.reattempt_date = date.fromisoformat(raw_date)
            except ValueError:
                service.agent.reattempt_date = None
        else:
            service.agent.reattempt_date = None

        service.agent.reattempt_slot = conversation.get("reattempt_slot")

    active_services[conversation_id] = service

    return service


@router.post("/conversations", dependencies=[Depends(_check_eval_rate_limit)])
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

    try:
        service = create_conversation_service(request.tms_api_key)

        # Attach ID after creation to preserve the helper interface.
        service.conversation_id = conversation_id

        ndr_record = database.get_latest_ndr_by_awb(awb)
        shipment = None
        tms_client = getattr(service, "tms_client", None)

        if ndr_record is None and tms_client is not None and hasattr(tms_client, "get_ndr_by_awb"):
            try:
                fetched_ndr = tms_client.get_ndr_by_awb(awb)
                if isinstance(fetched_ndr, dict):
                    database.upsert_ndr_records([fetched_ndr])
                    ndr_record = database.get_latest_ndr_by_awb(awb) or fetched_ndr
            except Exception:
                logger.warning(
                    "Unable to fetch NDR for %s from TMS during conversation start",
                    awb,
                )

        if tms_client is not None and hasattr(tms_client, "get_shipment"):
            try:
                shipment = tms_client.get_shipment(awb)
            except Exception:
                logger.warning(
                    "Unable to fetch shipment %s from TMS during conversation start",
                    awb,
                )

        raw_brand = (
            (ndr_record or {}).get("brand")
            or (shipment or {}).get("brand")
        )
        brand = raw_brand.strip() if isinstance(raw_brand, str) and raw_brand.strip() else None
        greeting, lang = _build_opening_greeting(shipment, ndr_record=ndr_record)
        overrides = load_brand_policies(settings.BRAND_POLICIES_JSON)
        lang = resolve_brand_language(brand, lang, overrides=overrides)
        if hasattr(service, "agent"):
            service.agent.language = lang
        if hasattr(service, "brand"):
            service.brand = brand

        database.create_conversation(
            conversation_id=conversation_id,
            awb=awb,
            brand=brand,
            tms_api_key=request.tms_api_key,
        )

        if lang != "en" and hasattr(service, "agent"):
            database.update_agent_state(
                conversation_id=conversation_id,
                agent_state=service.agent.state,
                agent_address=service.agent.address,
                language=lang,
            )

        database.save_message(
            conversation_id=conversation_id,
            sender="assistant",
            message_text=greeting
        )

        database.add_shipment_event(
            awb=awb,
            event_type="conversation_started",
            actor="system",
            detail="Automated web-chat conversation started",
            metadata={"conversation_id": conversation_id, "language": lang},
        )

        reminder_service.schedule_initial_reminder(
            conversation_id=conversation_id,
            awb=awb,
            language=lang,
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


@router.post("/conversations/{conversation_id}/messages", dependencies=[Depends(_check_eval_rate_limit)])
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

    with _acquire_conversation_lock(conversation_id):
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

        # Save incoming customer message and cancel any pending reminder.
        database.save_message(
            conversation_id=conversation_id,
            sender="customer",
            message_text=message
        )
        database.cancel_reminder(conversation_id)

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

            api_key = (
                request.tms_api_key
                or database.get_conversation_tms_key(conversation_id)
                or settings.TMS_API_KEY
            )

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

                database.update_agent_state(
                    conversation_id=conversation_id,
                    agent_state="idle",
                    agent_address=service.agent.address,
                    language=getattr(service.agent, "language", "en"),
                    reattempt_date=None,
                    reattempt_slot=None,
                )

                if getattr(service, "last_tms_write_failed", False):
                    database.update_resolution_status(
                        conversation_id, "awaiting_action"
                    )
                    database.add_shipment_event(
                        awb=awb,
                        event_type="tms_write_failed",
                        actor="system",
                        detail="TMS opt-out sync failed; local opt-out active, handed to ops",
                        metadata={"conversation_id": conversation_id},
                    )
                else:
                    database.update_resolution_status(conversation_id, "resolved")
                    database.add_shipment_event(
                        awb=awb,
                        event_type="opted_out",
                        actor="customer",
                        detail="Customer requested STOP opt-out",
                        metadata={"conversation_id": conversation_id},
                    )

                database.save_message(
                    conversation_id=conversation_id,
                    sender="assistant",
                    message_text=decision.response,
                )

                active_services.pop(conversation_id, None)

                return {"messages": []}

            reattempt_date = getattr(service.agent, "reattempt_date", None)
            database.update_agent_state(
                conversation_id=conversation_id,
                agent_state=service.agent.state,
                agent_address=service.agent.address,
                language=getattr(service.agent, "language", "en"),
                reattempt_date=(
                    reattempt_date.isoformat()
                    if hasattr(reattempt_date, "isoformat")
                    else reattempt_date
                ),
                reattempt_slot=getattr(service.agent, "reattempt_slot", None),
            )

            # Checks `last_tms_write_failed` first so failed writes never resolve.
            if getattr(service, "last_tms_write_failed", False):
                database.update_resolution_status(conversation_id, "awaiting_action")
                database.add_shipment_event(
                    awb=awb,
                    event_type="tms_write_failed",
                    actor="system",
                    detail=f"TMS write failed during {decision.action.value}; handed to ops",
                    metadata={"conversation_id": conversation_id},
                )
            elif decision.action in {
                ActionType.ADDRESS_UPDATE,
                ActionType.PREPAID,
                ActionType.RTO,
                ActionType.CLOSE_POLITELY,
            }:
                database.update_resolution_status(conversation_id, "resolved")
                database.add_shipment_event(
                    awb=awb,
                    event_type=f"{decision.action.value}_completed",
                    actor="assistant",
                    detail=f"Conversation resolved via {decision.action.value}",
                    metadata={"conversation_id": conversation_id},
                )
            elif (
                decision.action == ActionType.REATTEMPT
                and getattr(service, "pending_reattempt", None) is None
                and getattr(decision, "date", None)
                and getattr(decision, "slot", None)
            ):
                database.update_resolution_status(conversation_id, "resolved")
                database.add_shipment_event(
                    awb=awb,
                    event_type="reattempt_scheduled",
                    actor="assistant",
                    detail=f"Reattempt scheduled for {decision.date} ({decision.slot})",
                    metadata={"conversation_id": conversation_id},
                )
            elif (
                decision.action == ActionType.REDIRECT
                and getattr(decision, "reason", None) in {
                    "Pincode is not serviceable",
                    "Pincode serviceability could not be verified",
                }
            ):
                database.update_resolution_status(conversation_id, "awaiting_action")
                database.add_shipment_event(
                    awb=awb,
                    event_type="escalated_to_ops",
                    actor="system",
                    detail=decision.reason,
                    metadata={"conversation_id": conversation_id},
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
