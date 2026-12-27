from fastapi import APIRouter, HTTPException, Query

from app.config import settings
from app.services.brand_policy import load_brand_policies

router = APIRouter(prefix="/api/demo", tags=["Public Demo (Read-Only)"])


def _require_demo_enabled():
    if not settings.ENABLE_PUBLIC_DEMO:
        raise HTTPException(status_code=404, detail="Not Found")


# Strictly synthetic, non-PII demo dataset (never mixed with real TMS/SQLite data)
DEMO_NDR_RECORDS = [
    {
        "ndr_id": "DEMO-NDR-001",
        "awb": "DLV-DEMO-0001",
        "brand": "Wakefit",
        "reason_code": "CUSTOMER_NOT_REACHABLE",
        "courier_remark": "Demo: Customer phone unreachable on attempt 1",
        "attempt_no": 1,
        "attempted_at": "2026-12-27T09:15:00+05:30",
        "payment_mode": "COD",
        "cod_amount": 1899.0,
        "city": "Bengaluru",
        "pincode": "560001",
        "status": "open",
    },
    {
        "ndr_id": "DEMO-NDR-002",
        "awb": "DLV-DEMO-0002",
        "brand": "Plum",
        "reason_code": "ADDRESS_ISSUE",
        "courier_remark": "Demo: Landmark requested for house delivery",
        "attempt_no": 1,
        "attempted_at": "2026-12-27T09:40:00+05:30",
        "payment_mode": "COD",
        "cod_amount": 749.0,
        "city": "Pune",
        "pincode": "411001",
        "status": "resolved",
    },
    {
        "ndr_id": "DEMO-NDR-003",
        "awb": "DLV-DEMO-0003",
        "brand": "Wakefit",
        "reason_code": "COD_NOT_READY",
        "courier_remark": "Demo: Customer requested online prepaid link",
        "attempt_no": 2,
        "attempted_at": "2026-12-27T10:05:00+05:30",
        "payment_mode": "COD",
        "cod_amount": 2499.0,
        "city": "Mumbai",
        "pincode": "400001",
        "status": "resolved",
    },
    {
        "ndr_id": "DEMO-NDR-004",
        "awb": "DLV-DEMO-0004",
        "brand": "no_prepaid_brand",
        "reason_code": "FUTURE_DELIVERY_REQUESTED",
        "courier_remark": "Demo: Customer asked for afternoon slot",
        "attempt_no": 1,
        "attempted_at": "2026-12-27T10:25:00+05:30",
        "payment_mode": "COD",
        "cod_amount": 1299.0,
        "city": "Chennai",
        "pincode": "600001",
        "status": "resolved",
    },
    {
        "ndr_id": "DEMO-NDR-005",
        "awb": "DLV-DEMO-0005",
        "brand": "Plum",
        "reason_code": "CUSTOMER_REFUSED",
        "courier_remark": "Demo: Customer declined order on doorstep",
        "attempt_no": 2,
        "attempted_at": "2026-12-27T11:00:00+05:30",
        "payment_mode": "COD",
        "cod_amount": 999.0,
        "city": "New Delhi",
        "pincode": "110001",
        "status": "rto",
    },
    {
        "ndr_id": "DEMO-NDR-006",
        "awb": "DLV-DEMO-0006",
        "brand": "Wakefit",
        "reason_code": "ADDRESS_ISSUE",
        "courier_remark": "Demo: Unserviceable pincode escalated to ops",
        "attempt_no": 3,
        "attempted_at": "2026-12-27T11:20:00+05:30",
        "payment_mode": "PREPAID",
        "cod_amount": 0.0,
        "city": "Jaipur",
        "pincode": "302001",
        "status": "awaiting_action",
    },
]

DEMO_CONVERSATIONS = [
    {
        "conversation_id": "demo-conv-en-1",
        "awb": "DLV-DEMO-0001",
        "brand": "Wakefit",
        "created_at": "2026-12-27T09:16:00+05:30",
        "agent_state": "idle",
        "human_takeover": 0,
        "resolution_status": "resolved",
        "language": "en",
        "reattempt_date": "2026-12-28",
        "reattempt_slot": "afternoon",
        "resolved_at": "2026-12-27T09:20:00+05:30",
        "messages": [
            {"sender": "assistant", "message_text": "Hello! Our delivery partner could not reach you. Which date and slot works for a reattempt?", "created_at": "2026-12-27T09:16:00+05:30"},
            {"sender": "customer", "message_text": "Please deliver tomorrow afternoon.", "created_at": "2026-12-27T09:18:00+05:30"},
            {"sender": "assistant", "message_text": "Please confirm delivery on 2026-12-28 during the afternoon slot. Reply YES to confirm or NO to cancel.", "created_at": "2026-12-27T09:18:10+05:30"},
            {"sender": "customer", "message_text": "YES", "created_at": "2026-12-27T09:19:50+05:30"},
            {"sender": "assistant", "message_text": "Your delivery reattempt has been scheduled for 2026-12-28 during the afternoon slot.", "created_at": "2026-12-27T09:20:00+05:30"},
        ],
    },
    {
        "conversation_id": "demo-conv-hinglish-2",
        "awb": "DLV-DEMO-0002",
        "brand": "Plum",
        "created_at": "2026-12-27T09:42:00+05:30",
        "agent_state": "idle",
        "human_takeover": 0,
        "resolution_status": "resolved",
        "language": "hinglish",
        "reattempt_date": None,
        "reattempt_slot": None,
        "resolved_at": "2026-12-27T09:47:00+05:30",
        "messages": [
            {"sender": "assistant", "message_text": "Namaste! Address issue ke kaaran aapka shipment deliver nahi ho paaya. Kripya apna poora address, landmark aur 6-digit pincode share karein.", "created_at": "2026-12-27T09:42:00+05:30"},
            {"sender": "customer", "message_text": "Flat 12, Sector 5, mandir ke paas, Pune, 411001", "created_at": "2026-12-27T09:44:00+05:30"},
            {"sender": "assistant", "message_text": "Aapka pincode serviceable hai. Kripya confirm karein ki aapka address sahi hai.", "created_at": "2026-12-27T09:44:10+05:30"},
            {"sender": "customer", "message_text": "Haan sahi hai", "created_at": "2026-12-27T09:46:50+05:30"},
            {"sender": "assistant", "message_text": "Dhanyavaad. Aapka address confirm ho gaya hai aur update ke liye ready hai.", "created_at": "2026-12-27T09:47:00+05:30"},
        ],
    },
    {
        "conversation_id": "demo-conv-hi-3",
        "awb": "DLV-DEMO-0003",
        "brand": "Wakefit",
        "created_at": "2026-12-27T10:07:00+05:30",
        "agent_state": "idle",
        "human_takeover": 0,
        "resolution_status": "resolved",
        "language": "hi",
        "reattempt_date": None,
        "reattempt_slot": None,
        "resolved_at": "2026-12-27T10:11:00+05:30",
        "messages": [
            {"sender": "assistant", "message_text": "नमस्ते! नकद तैयार न होने के कारण आपकी COD डिलीवरी पूरी नहीं हो सकी। क्या आप ऑनलाइन प्रीपेड भुगतान पर स्विच करना चाहेंगे?", "created_at": "2026-12-27T10:07:00+05:30"},
            {"sender": "customer", "message_text": "हाँ, ऑनलाइन पेमेंट लिंक भेजें।", "created_at": "2026-12-27T10:09:00+05:30"},
            {"sender": "assistant", "message_text": "प्रीपेड भुगतान लिंक जनरेट कर दिया गया है।", "created_at": "2026-12-27T10:11:00+05:30"},
        ],
    },
    {
        "conversation_id": "demo-conv-ta-4",
        "awb": "DLV-DEMO-0004",
        "brand": "no_prepaid_brand",
        "created_at": "2026-12-27T10:27:00+05:30",
        "agent_state": "idle",
        "human_takeover": 0,
        "resolution_status": "resolved",
        "language": "ta",
        "reattempt_date": "2026-12-28",
        "reattempt_slot": "morning",
        "resolved_at": "2026-12-27T10:33:00+05:30",
        "messages": [
            {"sender": "assistant", "message_text": "வணக்கம்! எதிர்கால டெலிவரி தேதிக்கான உங்கள் கோரிக்கையைப் பதிவு செய்துள்ளோம். விரும்பிய தேதி மற்றும் நேரம் பகிரவும்.", "created_at": "2026-12-27T10:27:00+05:30"},
            {"sender": "customer", "message_text": "நாளை காலை டெலிவரி செய்யுங்கள்.", "created_at": "2026-12-27T10:30:00+05:30"},
            {"sender": "assistant", "message_text": "உங்கள் மறு டெலிவரி 2026-12-28 அன்று காலை நேரத்தில் திட்டமிடப்பட்டுள்ளது.", "created_at": "2026-12-27T10:33:00+05:30"},
        ],
    },
    {
        "conversation_id": "demo-conv-ops-5",
        "awb": "DLV-DEMO-0006",
        "brand": "Wakefit",
        "created_at": "2026-12-27T11:22:00+05:30",
        "agent_state": "idle",
        "human_takeover": 1,
        "resolution_status": "awaiting_action",
        "language": "en",
        "reattempt_date": None,
        "reattempt_slot": None,
        "resolved_at": None,
        "messages": [
            {"sender": "assistant", "message_text": "Unfortunately, delivery is not available at this pincode. Our operations team will review your request.", "created_at": "2026-12-27T11:23:00+05:30"},
        ],
    },
]


@router.get("/metrics")
def demo_metrics():
    _require_demo_enabled()
    return {
        "demo_mode": True,
        "label": "DEMO DATA (Synthetic)",
        "total_conversations": len(DEMO_CONVERSATIONS),
        "resolved_conversations": 4,
        "open_conversations": 0,
        "awaiting_action_conversations": 1,
        "opted_out_shipments": 0,
        "total_ndr_shipments": len(DEMO_NDR_RECORDS),
    }


@router.get("/analytics")
def demo_analytics():
    _require_demo_enabled()
    return {
        "demo_mode": True,
        "label": "DEMO DATA (Synthetic)",
        "total_shipments_tracked": len(DEMO_NDR_RECORDS),
        "total_contacted": len(DEMO_CONVERSATIONS),
        "open_conversations": 0,
        "awaiting_action": 1,
        "resolved": 4,
        "human_takeovers": 1,
        "opted_out": 0,
        "rescued_shipments": 4,
        "rto_confirmed": 1,
        "rescue_rate_percent": 66.7,
        "avg_resolution_minutes": 4.5,
        "median_resolution_minutes": 4.5,
        "outcome_breakdown": [
            {"outcome": "reattempt_scheduled", "count": 2},
            {"outcome": "address_updated", "count": 1},
            {"outcome": "prepaid_converted", "count": 1},
            {"outcome": "rto_confirmed", "count": 1},
            {"outcome": "awaiting_ops", "count": 1},
        ],
        "language_breakdown": [
            {"language": "en", "count": 2},
            {"language": "hinglish", "count": 1},
            {"language": "hi", "count": 1},
            {"language": "ta", "count": 1},
        ],
        "recent_events": [
            {"awb": "DLV-DEMO-0001", "event_type": "reattempt_completed", "actor": "assistant", "detail": "Demo: Reattempt scheduled for tomorrow afternoon", "created_at": "2026-12-27T09:20:00+05:30"},
            {"awb": "DLV-DEMO-0002", "event_type": "address_update_completed", "actor": "assistant", "detail": "Demo: Address updated with landmark", "created_at": "2026-12-27T09:47:00+05:30"},
            {"awb": "DLV-DEMO-0003", "event_type": "prepaid_completed", "actor": "assistant", "detail": "Demo: COD converted to prepaid", "created_at": "2026-12-27T10:11:00+05:30"},
            {"awb": "DLV-DEMO-0006", "event_type": "human_handoff", "actor": "system", "detail": "Demo: Escalated to operations for unserviceable pincode", "created_at": "2026-12-27T11:23:00+05:30"},
        ],
        "metric_definitions": {
            "rescue_rate_percent": "Synthetic demo ratio: rescued_shipments / total_shipments_tracked * 100",
        },
    }


@router.get("/ndr")
def demo_list_ndrs(
    search: str | None = None,
    brand: str | None = None,
    reason_code: str | None = None,
    payment_mode: str | None = None,
    attempt_no: int | None = Query(default=None, ge=1),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    _require_demo_enabled()
    filtered = DEMO_NDR_RECORDS
    if search and search.strip():
        q = search.strip().lower()
        filtered = [
            r for r in filtered
            if q in r["awb"].lower() or q in r["brand"].lower() or q in r["reason_code"].lower() or q in r["courier_remark"].lower()
        ]
    if brand:
        filtered = [r for r in filtered if r["brand"] == brand]
    if reason_code:
        filtered = [r for r in filtered if r["reason_code"] == reason_code]
    if payment_mode:
        filtered = [r for r in filtered if r["payment_mode"] == payment_mode]
    if attempt_no is not None:
        filtered = [r for r in filtered if r["attempt_no"] == attempt_no]

    return {
        "demo_mode": True,
        "label": "DEMO DATA (Synthetic)",
        "records": filtered[offset:offset + limit],
        "total": len(filtered),
        "limit": limit,
        "offset": offset,
        "data_stale": False,
        "data_warning": "Public Demo Mode: showing synthetic read-only NDR records.",
        "filters": {
            "brands": sorted({r["brand"] for r in DEMO_NDR_RECORDS}),
            "reason_codes": sorted({r["reason_code"] for r in DEMO_NDR_RECORDS}),
            "payment_modes": sorted({r["payment_mode"] for r in DEMO_NDR_RECORDS}),
            "attempt_numbers": sorted({r["attempt_no"] for r in DEMO_NDR_RECORDS}),
        },
    }


@router.get("/shipments/{awb}")
def demo_shipment_detail(awb: str):
    _require_demo_enabled()
    match = next((r for r in DEMO_NDR_RECORDS if r["awb"] == awb), None)
    if not match:
        raise HTTPException(status_code=404, detail="Synthetic demo shipment not found.")
    return {
        "demo_mode": True,
        "shipment": {
            "awb": match["awb"],
            "brand": match["brand"],
            "status": match["status"].upper(),
            "payment_mode": match["payment_mode"],
            "cod_amount": match["cod_amount"],
            "address": {
                "line1": "Demo Street 12",
                "city": match["city"],
                "pincode": match["pincode"],
            },
            "timeline": [
                {"at": match["attempted_at"], "event": "NDR_RECORDED", "detail": match["courier_remark"]},
            ],
        },
        "local_events": [
            {"event_type": "demo_record", "actor": "system", "detail": "Synthetic demo timeline event", "created_at": match["attempted_at"]},
        ],
    }


@router.get("/conversations")
def demo_list_conversations(
    status: str | None = None,
    search: str | None = None,
):
    _require_demo_enabled()
    items = DEMO_CONVERSATIONS
    if status and status != "all":
        items = [c for c in items if c["resolution_status"] == status]
    if search and search.strip():
        q = search.strip().lower()
        items = [
            c for c in items
            if q in c["awb"].lower() or q in c["conversation_id"].lower() or q in c["language"].lower()
        ]
    return {
        "demo_mode": True,
        "label": "DEMO DATA (Synthetic)",
        "conversations": [
            {k: v for k, v in c.items() if k != "messages"}
            for c in items
        ],
    }


@router.get("/conversations/{conversation_id}")
def demo_conversation_detail(conversation_id: str):
    _require_demo_enabled()
    convo = next((c for c in DEMO_CONVERSATIONS if c["conversation_id"] == conversation_id), None)
    if not convo:
        raise HTTPException(status_code=404, detail="Demo conversation not found.")
    return {
        "demo_mode": True,
        "conversation": {k: v for k, v in convo.items() if k != "messages"},
        "messages": convo["messages"],
    }


@router.get("/brands")
def demo_brands():
    _require_demo_enabled()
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
    return {"demo_mode": True, "brands": list(unique.values())}
