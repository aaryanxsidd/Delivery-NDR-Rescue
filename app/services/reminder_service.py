from datetime import datetime, timedelta, timezone

from app import database
from app.agents.conversation_agent import SUPPORTED_LANGUAGES


REMINDER_MESSAGES = {
    "en": (
        "Friendly reminder: We are still waiting for your response to "
        "resolve your delivery. Please reply with your preferred delivery "
        "slot, updated address, or payment preference."
    ),
    "hi": (
        "अनुस्मारक: हम आपकी डिलीवरी समस्या हल करने के लिए आपके उत्तर की "
        "प्रतीक्षा कर रहे हैं। कृपया अपना पसंदीदा डिलीवरी समय, सही पता, "
        "या भुगतान विकल्प बताएं।"
    ),
    "hinglish": (
        "Reminder: Hum aapki delivery issue solve karne ke liye aapke reply "
        "ka wait kar rahe hain. Kripya apna preferred delivery slot, "
        "sahi address, ya payment option batayein."
    ),
    "ta": (
        "நினைவூட்டல்: உங்கள் டெலிவரி சிக்கலைத் தீர்க்க உங்கள் பதிலுக்காக "
        "காத்திருக்கிறோம். விருப்பமான டெலிவரி நேரம், சரியான முகவரி "
        "அல்லது கட்டண முறையைத் தெரிவிக்கவும்."
    ),
}


def get_reminder_text(language: str = "en") -> str:
    """Return a localized one-time reminder message."""
    lang = language if language in SUPPORTED_LANGUAGES else "en"
    return REMINDER_MESSAGES.get(lang, REMINDER_MESSAGES["en"])


def schedule_initial_reminder(
    conversation_id: str,
    awb: str,
    language: str = "en",
    delay_minutes: int = 30,
) -> bool:
    """Schedule at most one reminder for a newly started conversation."""
    scheduled_for = (
        datetime.now(timezone.utc) + timedelta(minutes=delay_minutes)
    ).isoformat()

    created = database.schedule_reminder(
        conversation_id=conversation_id,
        awb=awb,
        scheduled_for=scheduled_for,
        language=language,
        channel="web_chat",
    )

    if created:
        database.add_shipment_event(
            awb=awb,
            event_type="reminder_scheduled",
            actor="system",
            detail=f"One-time web-chat reminder scheduled for {scheduled_for}",
            metadata={
                "conversation_id": conversation_id,
                "channel": "web_chat",
                "scheduled_for": scheduled_for,
            },
        )

    return created


def process_due_reminders(
    now: datetime | None = None,
    escalation_grace_minutes: int = 30,
) -> dict:
    """
    Process due scheduled reminders and escalate unanswered delivered ones:
    1. Scheduled reminders whose `scheduled_for <= now` are generated and
       delivered to local `web_chat` (`status = 'delivered'`).
    2. Delivered reminders whose `delivered_at <= now - grace` without a
       customer reply are escalated to ops (`awaiting_action`, `status = 'escalated'`).
    """
    current_time = now or datetime.now(timezone.utc)
    now_iso = current_time.isoformat()

    due = database.list_due_reminders(now_iso)

    stats = {
        "checked": len(due),
        "generated": 0,
        "delivered_web_chat": 0,
        "escalated": 0,
        "cancelled": 0,
    }

    for item in due:
        cid = item["conversation_id"]
        awb = item["awb"]

        should_cancel = (
            database.is_opted_out(awb)
            or bool(item.get("human_takeover"))
            or item.get("resolution_status") != "open"
            or database.has_customer_reply(cid)
        )

        if should_cancel:
            database.cancel_reminder(cid)
            database.add_shipment_event(
                awb=awb,
                event_type="reminder_cancelled",
                actor="system",
                detail="Scheduled reminder cancelled before sending",
                metadata={"conversation_id": cid},
            )
            stats["cancelled"] += 1
            continue

        # 1. Generate localized reminder text.
        text = get_reminder_text(item.get("language") or "en")
        database.update_reminder_stage(
            conversation_id=cid,
            status="generated",
            reminder_text=text,
            generated_at=now_iso,
        )
        stats["generated"] += 1

        # 2. Deliver to web-chat conversation (no external WhatsApp claim).
        database.save_message(
            conversation_id=cid,
            sender="assistant",
            message_text=text,
        )
        database.update_reminder_stage(
            conversation_id=cid,
            status="delivered",
            delivered_at=now_iso,
        )
        database.add_shipment_event(
            awb=awb,
            event_type="reminder_delivered",
            actor="assistant",
            detail="Delivered one-time reminder in web-chat",
            metadata={"conversation_id": cid, "channel": "web_chat"},
        )
        stats["delivered_web_chat"] += 1

    # Pass 2: Escalate delivered reminders whose reply grace window expired.
    cutoff_iso = (
        current_time - timedelta(minutes=escalation_grace_minutes)
    ).isoformat()
    ready_for_escalation = database.list_delivered_reminders_ready_for_escalation(
        cutoff_iso
    )

    for item in ready_for_escalation:
        cid = item["conversation_id"]
        awb = item["awb"]

        if (
            database.is_opted_out(awb)
            or bool(item.get("human_takeover"))
            or item.get("resolution_status") != "open"
            or database.has_customer_reply(cid)
        ):
            database.cancel_reminder(cid)
            continue

        database.update_resolution_status(cid, "awaiting_action")
        database.update_reminder_stage(
            conversation_id=cid,
            status="escalated",
            escalated_at=now_iso,
        )
        database.add_shipment_event(
            awb=awb,
            event_type="reminder_escalated",
            actor="system",
            detail="No customer reply after one reminder; handed over to operations",
            metadata={"conversation_id": cid},
        )
        stats["escalated"] += 1

    return stats
