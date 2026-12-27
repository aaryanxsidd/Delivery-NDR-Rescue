
import copy
import hmac
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field

from app import database
from app.auth import require_operator_auth
from app.config import settings
from app.db_driver import diagnose_turso_connectivity
from app.services.brand_policy import (
    get_brand_policy,
    is_action_allowed,
    load_brand_policies,
)
from app.services.tms_client import TMSClient
from app.services import ndr_ingestion, reminder_service

import time
import logging


router = APIRouter(
    prefix="/api/ops",
    tags=["Operations Dashboard"],
    dependencies=[Depends(require_operator_auth)],
)


@router.get("/diagnostics/db")
def get_database_diagnostics():
    """Protected diagnostic check for Turso DNS and outbound HTTPS connectivity."""
    return {
        "database": database.get_db_status(),
        "connectivity": diagnose_turso_connectivity(),
    }


def _mask_phone(phone: str | None) -> str | None:
    if not phone or not isinstance(phone, str):
        return phone
    digits = "".join(ch for ch in phone if ch.isdigit())
    if len(digits) <= 4:
        return "*" * len(digits) if digits else phone
    return ("*" * (len(digits) - 4)) + digits[-4:]


def _mask_email(email: str | None) -> str | None:
    if not email or not isinstance(email, str) or "@" not in email:
        return "[EMAIL_REDACTED]" if email else email
    local, domain = email.split("@", 1)
    masked_local = (local[0] + "***") if local else "***"
    return f"{masked_local}@{domain}"


def sanitize_shipment_pii(shipment: dict) -> dict:
    """Mask sensitive customer phone/email while preserving operational fields."""
    sanitized = copy.deepcopy(shipment)
    customer = sanitized.get("customer")
    if isinstance(customer, dict):
        if "phone" in customer and customer["phone"]:
            customer["phone"] = _mask_phone(str(customer["phone"]))
        if "email" in customer and customer["email"]:
            customer["email"] = _mask_email(str(customer["email"]))
    if "customer_phone" in sanitized and sanitized["customer_phone"]:
        sanitized["customer_phone"] = _mask_phone(str(sanitized["customer_phone"]))
    if "customer_email" in sanitized and sanitized["customer_email"]:
        sanitized["customer_email"] = _mask_email(str(sanitized["customer_email"]))
    return sanitized


# ---------------------------------------------------------
# REQUEST MODELS
# ---------------------------------------------------------

class OperatorMessageRequest(BaseModel):
    text: str = Field(min_length=1, max_length=5000)


class ResolutionStatusRequest(BaseModel):
    status: str


class ReattemptRequest(BaseModel):
    date: str = Field(min_length=10, max_length=10)
    slot: str = Field(min_length=1, max_length=50)
    note: str = Field(min_length=1, max_length=500)
    idempotency_key: str = Field(min_length=8, max_length=100)


class AddressUpdateRequest(BaseModel):
    line1: str = Field(min_length=3, max_length=200)
    landmark: str = Field(min_length=1, max_length=200)
    city: str = Field(min_length=2, max_length=100)
    pincode: str = Field(min_length=6, max_length=6)
    idempotency_key: str = Field(min_length=8, max_length=100)


class PrepaidConversionRequest(BaseModel):
    idempotency_key: str = Field(min_length=8, max_length=100)


class RTORequest(BaseModel):
    reason: str = Field(min_length=3, max_length=300)
    idempotency_key: str = Field(min_length=8, max_length=100)


class OptOutRequest(BaseModel):
    idempotency_key: str = Field(min_length=8, max_length=100)


# ---------------------------------------------------------
# CONVERSATIONS
# ---------------------------------------------------------

def _enforce_brand_policy_for_awb(awb: str, action: str):
    """Raise HTTP 403 if the action is disabled by the shipment's brand policy."""
    brand_name = database.get_brand_for_awb(awb)
    overrides = load_brand_policies(settings.BRAND_POLICIES_JSON)
    if not is_action_allowed(brand_name, action, overrides=overrides):
        policy = get_brand_policy(brand_name, overrides=overrides)
        database.add_shipment_event(
            awb=awb,
            event_type="brand_policy_blocked",
            actor="operator",
            detail=f"Manual action '{action}' blocked by brand policy ({policy.brand_id})",
        )
        raise HTTPException(
            status_code=403,
            detail=f"Action '{action}' is disabled by brand policy for '{policy.display_name}'",
        )


@router.get("/brands")
def list_brand_policies():
    """List configured brand policies enforced by the backend."""
    policies = load_brand_policies(settings.BRAND_POLICIES_JSON)
    unique = {}
    for pol in policies.values():
        unique[pol.brand_id] = {
            "brand_id": pol.brand_id,
            "display_name": pol.display_name,
            "supported_languages": list(pol.supported_languages),
            "tone": pol.tone,
            "allowed_actions": sorted(pol.allowed_actions),
            "disabled_actions": sorted(pol.disabled_actions),
        }
    return {"brands": list(unique.values())}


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


@router.post("/conversations/{conversation_id}/chat-link")
def generate_customer_chat_link(conversation_id: str):
    """Generate a signed, conversation-scoped customer chat link."""
    from app.api.customer_chat import create_customer_chat_token

    conversation = database.get_conversation(conversation_id)
    if not conversation:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found"
        )

    token = create_customer_chat_token(conversation_id)
    return {
        "conversation_id": conversation_id,
        "token": token,
        "chat_path": f"/chat?token={token}",
    }


@router.get("/metrics")
def get_ops_metrics():
    """Return local operational metrics."""

    return database.get_dashboard_metrics()


@router.get("/analytics")
def get_ops_analytics():
    """Return real operational analytics computed from SQLite."""

    return database.get_analytics_metrics()


@router.post("/conversations/{conversation_id}/takeover")
def take_over_conversation(conversation_id: str):
    """Enable human takeover for a conversation."""

    conversation = database.get_conversation(conversation_id)
    if not conversation:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found"
        )

    database.set_human_takeover(conversation_id, True)
    database.cancel_reminder(conversation_id)
    database.add_shipment_event(
        awb=conversation["awb"],
        event_type="human_takeover_enabled",
        actor="operator",
        detail="Operator took over the conversation",
        metadata={"conversation_id": conversation_id},
    )

    return {
        "conversation_id": conversation_id,
        "human_takeover": True,
        "message": "Human takeover enabled"
    }


@router.post("/conversations/{conversation_id}/release")
def release_conversation(conversation_id: str):
    """Release a conversation back to the automated agent."""

    conversation = database.get_conversation(conversation_id)
    if not conversation:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found"
        )

    database.set_human_takeover(conversation_id, False)
    database.add_shipment_event(
        awb=conversation["awb"],
        event_type="human_takeover_released",
        actor="operator",
        detail="Operator released conversation back to automated agent",
        metadata={"conversation_id": conversation_id},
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

# ---------------------------------------------------------
# SHIPMENT DETAILS — TMS INTEGRATION
# ---------------------------------------------------------

@router.get("/shipments/{awb}")
def get_ops_shipment(awb: str):
    """Retrieve individual shipment details from TMS."""

    awb = awb.strip()

    if not awb:
        raise HTTPException(
            status_code=400,
            detail="AWB cannot be empty"
        )

    try:
        client = TMSClient()
        shipment = client.get_shipment(awb)

        if not isinstance(shipment, dict):
            raise ValueError("Unexpected shipment response format")

        return {
            "success": True,
            "shipment": sanitize_shipment_pii(shipment),
            "local_events": database.get_shipment_events(awb),
        }

    except HTTPException:
        raise

    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc)
        )

    except Exception:
        logging.getLogger(__name__).exception(
            "Unable to retrieve shipment details for AWB %s",
            awb
        )

        raise HTTPException(
            status_code=502,
            detail="Unable to retrieve shipment details from TMS"
        )


@router.get("/shipments/{awb}/timeline")
def get_shipment_timeline(awb: str):
    """Retrieve the local chronological event timeline for a shipment."""

    awb = awb.strip()
    if not awb:
        raise HTTPException(status_code=400, detail="AWB cannot be empty")

    events = database.get_shipment_events(awb)
    return {
        "awb": awb,
        "count": len(events),
        "events": events,
    }


@router.post("/ndr/ingest")
def trigger_incremental_ndr_ingestion(
    max_pages: int = Query(default=5, ge=1, le=20),
    reserve_slots: int = Query(default=10, ge=0, le=25),
):
    """Trigger incremental NDR ingestion while reserving TMS rate-limit headroom."""

    try:
        stats = ndr_ingestion.ingest_incremental_ndrs(
            max_pages=max_pages,
            reserve_slots=reserve_slots,
        )
        return {"success": True, **stats}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        logging.getLogger(__name__).exception("Incremental NDR ingestion failed")
        raise HTTPException(
            status_code=502,
            detail="Unable to ingest NDR records from TMS",
        )


@router.post("/reminders/process")
def process_due_reminders_endpoint():
    """Process due scheduled web-chat reminders and escalate unanswered ones."""

    stats = reminder_service.process_due_reminders()
    return {"success": True, **stats}


@router.get("/reminders/{conversation_id}")
def get_conversation_reminder(conversation_id: str):
    """Inspect the one-reminder status for a conversation."""

    reminder = database.get_reminder(conversation_id)
    if not reminder:
        raise HTTPException(status_code=404, detail="Reminder not found")
    return {"reminder": reminder}


# ---------------------------------------------------------
# NDR MANAGEMENT — TMS SANDBOX INTEGRATION
# ---------------------------------------------------------

_ndr_cache = {
    "records": None,
    "cached_at": 0
}

NDR_CACHE_SECONDS = 300

# Prevent multiple requests from refreshing the NDR cache simultaneously.
_ndr_refresh_lock = threading.Lock()

# Ref-counted per-idempotency-key locks to serialize concurrent duplicate ops writes
# without unbounded dictionary growth (single-process only).
_idempotency_locks_guard = threading.Lock()
_idempotency_locks: dict[str, list] = {}


@contextmanager
def _acquire_idempotency_lock(key: str):
    """Serialize in-flight operations sharing the same idempotency key."""
    with _idempotency_locks_guard:
        entry = _idempotency_locks.get(key)
        if entry is None:
            entry = [threading.Lock(), 0]
            _idempotency_locks[key] = entry
        entry[1] += 1
        lock = entry[0]

    lock.acquire()
    try:
        yield
    finally:
        lock.release()
        with _idempotency_locks_guard:
            entry[1] -= 1
            if entry[1] <= 0:
                _idempotency_locks.pop(key, None)


@router.get("/ndr")
def list_ndr_records(
    search: str | None = None,
    brand: str | None = None,
    reason_code: str | None = None,
    payment_mode: str | None = None,
    attempt_no: int | None = Query(default=None, ge=1),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    refresh: bool = Query(default=False),
):
    """List NDR records from incremental SQLite storage without full-table re-downloads."""

    logger = logging.getLogger(__name__)
    data_stale = False
    data_warning = None

    try:
        _, existing_total = database.list_ingested_ndrs(limit=1, offset=0)
        initial_sync_done = (
            database.get_ingestion_state("ndr_initial_sync_completed") == "true"
        )
        pending_next_page = database.get_ingestion_state("ndr_next_page")

        if not initial_sync_done or refresh or pending_next_page:
            with _ndr_refresh_lock:
                _, existing_total = database.list_ingested_ndrs(limit=1, offset=0)
                initial_sync_done = (
                    database.get_ingestion_state("ndr_initial_sync_completed") == "true"
                )
                pending_next_page = database.get_ingestion_state("ndr_next_page")
                if not initial_sync_done or refresh or pending_next_page:
                    try:
                        ndr_ingestion.ingest_incremental_ndrs(
                            max_pages=20,
                            reserve_slots=5,
                        )
                    except database.DatabaseUnavailableError:
                        raise
                    except Exception:
                        logger.exception(
                            "Incremental NDR refresh failed"
                        )
                        if existing_total == 0:
                            raise HTTPException(
                                status_code=502,
                                detail="Unable to retrieve NDR records from TMS",
                            )
                        data_stale = True
                        data_warning = (
                            "TMS refresh failed. Showing previously "
                            "ingested NDR data."
                        )

        records, total = database.list_ingested_ndrs(
            search=search,
            brand=brand,
            reason_code=reason_code,
            payment_mode=payment_mode,
            attempt_no=attempt_no,
            limit=limit,
            offset=offset,
        )

        remaining_next_page = database.get_ingestion_state("ndr_next_page")
        raw_tms_total = database.get_ingestion_state("ndr_tms_total")
        tms_total = int(raw_tms_total) if raw_tms_total and raw_tms_total.isdigit() else None
        if remaining_next_page and not data_warning:
            data_stale = True
            _, ingested_all = database.list_ingested_ndrs(limit=1, offset=0)
            if tms_total:
                data_warning = (
                    f"Synced {ingested_all} of {tms_total} TMS NDR records "
                    "(rate-limit safe batch). Click Refresh to ingest remaining pages."
                )
            else:
                data_warning = (
                    f"Partial NDR sync ({ingested_all} records ingested so far). "
                    "Click Refresh to ingest remaining pages."
                )
        filters = database.get_ingested_ndr_filters()

        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "records": records,
            "data_stale": data_stale,
            "data_warning": data_warning,
            "filters": filters,
        }

    except HTTPException:
        raise

    except database.DatabaseUnavailableError:
        raise

    except Exception:
        logger.exception("Unable to retrieve NDR records")

        raise HTTPException(
            status_code=502,
            detail="Unable to retrieve NDR records from TMS"
        )


# ---------------------------------------------------------
# NDR ACTION — SCHEDULE DELIVERY REATTEMPT
# ---------------------------------------------------------

@router.post("/ndr/{awb}/reattempt")
def schedule_ndr_reattempt(
    awb: str,
    request: ReattemptRequest
):
    """Schedule a delivery reattempt through TMS."""

    awb = awb.strip()

    if not awb:
        raise HTTPException(
            status_code=400,
            detail="AWB cannot be empty"
        )

    _enforce_brand_policy_for_awb(awb, "reattempt")

    try:
        with _acquire_idempotency_lock(request.idempotency_key):
            try:
                claimed, cached = database.claim_idempotency_key(
                    request.idempotency_key, awb=awb, operation="ops_reattempt"
                )
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc))
            if not claimed and cached is not None:
                return {
                    "success": True,
                    "awb": awb,
                    "deduplicated": True,
                    "tms_response": cached["response"],
                }

            client = TMSClient()
            attempt_started_at = datetime.now(timezone.utc).isoformat()

            try:
                result = client.reattempt_shipment(
                    awb=awb,
                    date=request.date,
                    slot=request.slot,
                    note=request.note,
                    idempotency_key=request.idempotency_key
                )
            except Exception:
                verify_fn = getattr(client, "verify_write_outcome", None)
                verified = (
                    verify_fn(
                        awb,
                        "reattempt",
                        {
                            "date": request.date,
                            "slot": request.slot,
                            "after": attempt_started_at,
                        },
                    )
                    if callable(verify_fn)
                    else False
                )
                if verified is True:
                    result = {"verified": True}
                else:
                    raise

            database.save_idempotent_result(
                idempotency_key=request.idempotency_key,
                awb=awb,
                operation="ops_reattempt",
                response_data=result if isinstance(result, dict) else None,
            )
            database.add_shipment_event(
                awb=awb,
                event_type="reattempt_scheduled",
                actor="operator",
                detail=f"Operator scheduled reattempt for {request.date} ({request.slot})",
            )

            return {
                "success": True,
                "awb": awb,
                "tms_response": result
            }

    except HTTPException as exc:
        if exc.status_code != 409:
            database.release_idempotency_claim(request.idempotency_key, awb, "ops_reattempt")
        raise

    except ValueError as exc:
        database.release_idempotency_claim(request.idempotency_key, awb, "ops_reattempt")
        raise HTTPException(
            status_code=400,
            detail=str(exc)
        )

    except Exception:
        database.release_idempotency_claim(request.idempotency_key, awb, "ops_reattempt")
        logging.getLogger(__name__).exception(
            "Unable to schedule reattempt for AWB %s",
            awb
        )

        raise HTTPException(
            status_code=502,
            detail="TMS reattempt request failed"
        )


# ---------------------------------------------------------
# NDR ACTION — UPDATE DELIVERY ADDRESS
# ---------------------------------------------------------

@router.post("/ndr/{awb}/address")
def update_ndr_address(
    awb: str,
    request: AddressUpdateRequest
):
    """Update a shipment's delivery address through TMS."""

    awb = awb.strip()

    if not awb:
        raise HTTPException(
            status_code=400,
            detail="AWB cannot be empty"
        )

    if not request.pincode.isdigit():
        raise HTTPException(
            status_code=400,
            detail="Pincode must contain exactly 6 digits"
        )

    _enforce_brand_policy_for_awb(awb, "address_update")

    try:
        with _acquire_idempotency_lock(request.idempotency_key):
            try:
                claimed, cached = database.claim_idempotency_key(
                    request.idempotency_key, awb=awb, operation="ops_address_update"
                )
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc))
            if not claimed and cached is not None:
                return {
                    "success": True,
                    "awb": awb,
                    "deduplicated": True,
                    "tms_response": cached["response"],
                }

            client = TMSClient()

            try:
                result = client.update_address(
                    awb=awb,
                    line1=request.line1,
                    landmark=request.landmark,
                    city=request.city,
                    pincode=request.pincode,
                    idempotency_key=request.idempotency_key
                )
            except Exception:
                verify_fn = getattr(client, "verify_write_outcome", None)
                verified = (
                    verify_fn(
                        awb,
                        "address_update",
                        {"pincode": request.pincode, "line1": request.line1},
                    )
                    if callable(verify_fn)
                    else False
                )
                if verified is True:
                    result = {"verified": True}
                else:
                    raise

            database.save_idempotent_result(
                idempotency_key=request.idempotency_key,
                awb=awb,
                operation="ops_address_update",
                response_data=result if isinstance(result, dict) else None,
            )
            database.add_shipment_event(
                awb=awb,
                event_type="address_updated",
                actor="operator",
                detail=f"Operator updated delivery address ({request.city})",
            )

            return {
                "success": True,
                "awb": awb,
                "tms_response": result
            }

    except HTTPException as exc:
        if exc.status_code != 409:
            database.release_idempotency_claim(request.idempotency_key, awb, "ops_address_update")
        raise

    except ValueError as exc:
        database.release_idempotency_claim(request.idempotency_key, awb, "ops_address_update")
        raise HTTPException(
            status_code=400,
            detail=str(exc)
        )

    except Exception:
        database.release_idempotency_claim(request.idempotency_key, awb, "ops_address_update")
        logging.getLogger(__name__).exception(
            "Unable to update address for AWB %s",
            awb
        )

        raise HTTPException(
            status_code=502,
            detail="TMS address update request failed"
        )


# ---------------------------------------------------------
# NDR ACTION — CONVERT COD TO PREPAID
# ---------------------------------------------------------

@router.post("/ndr/{awb}/prepaid")
def convert_ndr_to_prepaid(
    awb: str,
    request: PrepaidConversionRequest
):
    """Request COD to prepaid conversion through TMS."""

    awb = awb.strip()

    if not awb:
        raise HTTPException(
            status_code=400,
            detail="AWB cannot be empty"
        )

    _enforce_brand_policy_for_awb(awb, "prepaid")

    try:
        with _acquire_idempotency_lock(request.idempotency_key):
            try:
                claimed, cached = database.claim_idempotency_key(
                    request.idempotency_key, awb=awb, operation="ops_prepaid"
                )
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc))
            if not claimed and cached is not None:
                return {
                    "success": True,
                    "awb": awb,
                    "deduplicated": True,
                    "tms_response": cached["response"],
                }

            client = TMSClient()

            try:
                result = client.convert_to_prepaid(
                    awb=awb,
                    idempotency_key=request.idempotency_key
                )
            except Exception:
                verify_fn = getattr(client, "verify_write_outcome", None)
                verified = (
                    verify_fn(awb, "prepaid", {})
                    if callable(verify_fn)
                    else False
                )
                if verified is True:
                    result = {"verified": True}
                else:
                    raise

            database.save_idempotent_result(
                idempotency_key=request.idempotency_key,
                awb=awb,
                operation="ops_prepaid",
                response_data=result if isinstance(result, dict) else None,
            )
            database.add_shipment_event(
                awb=awb,
                event_type="prepaid_converted",
                actor="operator",
                detail="Operator converted shipment from COD to prepaid",
            )

            return {
                "success": True,
                "awb": awb,
                "tms_response": result
            }

    except HTTPException as exc:
        if exc.status_code != 409:
            database.release_idempotency_claim(request.idempotency_key, awb, "ops_prepaid")
        raise

    except ValueError as exc:
        database.release_idempotency_claim(request.idempotency_key, awb, "ops_prepaid")
        raise HTTPException(
            status_code=400,
            detail=str(exc)
        )

    except Exception:
        database.release_idempotency_claim(request.idempotency_key, awb, "ops_prepaid")
        logging.getLogger(__name__).exception(
            "Unable to convert shipment %s to prepaid",
            awb
        )

        raise HTTPException(
            status_code=502,
            detail="TMS prepaid conversion request failed"
        )


# ---------------------------------------------------------
# NDR ACTION — MARK SHIPMENT AS RETURN TO ORIGIN
# ---------------------------------------------------------

@router.post("/ndr/{awb}/rto")
def mark_ndr_as_rto(
    awb: str,
    request: RTORequest
):
    """Mark a shipment for Return to Origin through TMS."""

    awb = awb.strip()
    reason = request.reason.strip()

    if not awb:
        raise HTTPException(
            status_code=400,
            detail="AWB cannot be empty"
        )

    if len(reason) < 3:
        raise HTTPException(
            status_code=400,
            detail="RTO reason must contain at least 3 characters"
        )

    _enforce_brand_policy_for_awb(awb, "rto")

    try:
        with _acquire_idempotency_lock(request.idempotency_key):
            try:
                claimed, cached = database.claim_idempotency_key(
                    request.idempotency_key, awb=awb, operation="ops_rto"
                )
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc))
            if not claimed and cached is not None:
                return {
                    "success": True,
                    "awb": awb,
                    "deduplicated": True,
                    "tms_response": cached["response"],
                }

            client = TMSClient()

            try:
                result = client.mark_rto(
                    awb=awb,
                    reason=reason,
                    idempotency_key=request.idempotency_key
                )
            except Exception:
                verify_fn = getattr(client, "verify_write_outcome", None)
                verified = (
                    verify_fn(awb, "rto", {})
                    if callable(verify_fn)
                    else False
                )
                if verified is True:
                    result = {"verified": True}
                else:
                    raise

            database.save_idempotent_result(
                idempotency_key=request.idempotency_key,
                awb=awb,
                operation="ops_rto",
                response_data=result if isinstance(result, dict) else None,
            )
            database.add_shipment_event(
                awb=awb,
                event_type="rto_marked",
                actor="operator",
                detail=f"Operator marked shipment as RTO ({reason})",
            )

            return {
                "success": True,
                "awb": awb,
                "tms_response": result
            }

    except HTTPException as exc:
        if exc.status_code != 409:
            database.release_idempotency_claim(request.idempotency_key, awb, "ops_rto")
        raise

    except ValueError as exc:
        database.release_idempotency_claim(request.idempotency_key, awb, "ops_rto")
        raise HTTPException(
            status_code=400,
            detail=str(exc)
        )

    except Exception:
        database.release_idempotency_claim(request.idempotency_key, awb, "ops_rto")
        logging.getLogger(__name__).exception(
            "Unable to mark shipment %s as RTO",
            awb
        )

        raise HTTPException(
            status_code=502,
            detail="TMS RTO request failed"
        )


# ---------------------------------------------------------
# NDR ACTION — CUSTOMER OPT-OUT
# ---------------------------------------------------------

@router.post("/ndr/{awb}/opt-out")
def opt_out_ndr_customer(
    awb: str,
    request: OptOutRequest
):
    """Register a customer's request to stop further messages."""

    awb = awb.strip()

    if not awb:
        raise HTTPException(
            status_code=400,
            detail="AWB cannot be empty"
        )

    try:
        with _acquire_idempotency_lock(request.idempotency_key):
            try:
                claimed, cached = database.claim_idempotency_key(
                    request.idempotency_key, awb=awb, operation="ops_opt_out"
                )
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc))
            if not claimed and cached is not None:
                return {
                    "success": True,
                    "awb": awb,
                    "deduplicated": True,
                    "tms_response": cached["response"],
                }

            client = TMSClient()

            try:
                result = client.opt_out_customer(
                    awb=awb,
                    idempotency_key=request.idempotency_key
                )
            except Exception:
                verify_fn = getattr(client, "verify_write_outcome", None)
                verified = (
                    verify_fn(awb, "opt_out", {})
                    if callable(verify_fn)
                    else False
                )
                if verified is True:
                    result = {"verified": True}
                else:
                    raise

            database.add_opt_out(awb)
            database.save_idempotent_result(
                idempotency_key=request.idempotency_key,
                awb=awb,
                operation="ops_opt_out",
                response_data=result if isinstance(result, dict) else None,
            )
            database.add_shipment_event(
                awb=awb,
                event_type="opted_out",
                actor="operator",
                detail="Operator registered customer opt-out",
            )

            return {
                "success": True,
                "awb": awb,
                "tms_response": result
            }

    except HTTPException as exc:
        if exc.status_code != 409:
            database.release_idempotency_claim(request.idempotency_key, awb, "ops_opt_out")
        raise

    except ValueError as exc:
        database.release_idempotency_claim(request.idempotency_key, awb, "ops_opt_out")
        raise HTTPException(
            status_code=400,
            detail=str(exc)
        )

    except Exception:
        database.release_idempotency_claim(request.idempotency_key, awb, "ops_opt_out")
        logging.getLogger(__name__).exception(
            "Unable to register customer opt-out for AWB %s",
            awb
        )

        raise HTTPException(
            status_code=502,
            detail="TMS customer opt-out request failed"
        )


# ---------------------------------------------------------
# AUTHENTICATED SCHEDULED PROCESSING (SERVERLESS CRON)
# ---------------------------------------------------------

cron_router = APIRouter(prefix="/api/cron", tags=["Scheduled Processing"])


def _verify_cron_secret(authorization: str | None = Header(default=None)):
    expected = settings.CRON_SECRET
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="CRON_SECRET is not configured.",
        )
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing cron authorization.")
    token = authorization[len("Bearer "):].strip()
    if not hmac.compare_digest(token, expected):
        raise HTTPException(status_code=403, detail="Invalid cron authorization.")


@cron_router.post("/tick", dependencies=[Depends(_verify_cron_secret)])
def run_scheduled_tick():
    """Idempotently execute outbox jobs, due reminders, and incremental NDR ingestion."""
    from app.services import outbox_service
    return outbox_service.process_worker_tick(max_pages=2, reserve_slots=12)
