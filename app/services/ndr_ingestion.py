from app import database
from app.services.tms_client import TMSClient


def ingest_incremental_ndrs(
    client: TMSClient | None = None,
    max_pages: int = 5,
    reserve_slots: int = 10,
) -> dict:
    """
    Incrementally ingest open NDRs from TMS into SQLite.

    - Preserves a fixed `ndr_sweep_since` watermark across interrupted multi-page
      sweeps so `ndr_last_attempted_at` only advances once `next_page` is None.
    - Reserves `reserve_slots` in the shared 30 req/min RateLimiter so
      background ingestion never starves evaluation or live ops requests.
    - Deduplicates records by `ndr_id` and records timeline events for new NDRs.
    """
    tms = client or TMSClient()

    saved_next_page = database.get_ingestion_state("ndr_next_page")
    start_page = int(saved_next_page) if saved_next_page else 1

    if start_page > 1:
        sweep_since = database.get_ingestion_state("ndr_sweep_since") or None
        max_attempted = database.get_ingestion_state("ndr_sweep_max_attempted") or (sweep_since or "")
    else:
        sweep_since = database.get_ingestion_state("ndr_last_attempted_at") or None
        max_attempted = sweep_since or ""
        database.set_ingestion_state("ndr_sweep_since", sweep_since or "")
        database.set_ingestion_state("ndr_sweep_max_attempted", max_attempted)

    fetch_result = tms.get_incremental_ndrs(
        since=sweep_since,
        start_page=start_page,
        max_pages=max_pages,
        reserve_slots=reserve_slots,
    )

    if fetch_result.get("total") is not None:
        database.set_ingestion_state("ndr_tms_total", str(fetch_result["total"]))

    records = fetch_result["records"]
    existing_ids = set()
    if records:
        ndr_ids = [r.get("ndr_id") for r in records if r.get("ndr_id")]
        if ndr_ids:
            with database.get_connection() as connection:
                placeholders = ",".join("?" for _ in ndr_ids)
                rows = connection.execute(
                    f"SELECT ndr_id FROM ndr_records WHERE ndr_id IN ({placeholders})",
                    ndr_ids,
                ).fetchall()
                existing_ids = {row["ndr_id"] for row in rows}

    upsert_stats = database.upsert_ndr_records(records)

    for record in records:
        ndr_id = record.get("ndr_id")
        awb = record.get("awb")
        attempted_at = record.get("attempted_at") or ""
        if attempted_at > max_attempted:
            max_attempted = attempted_at

        if ndr_id and awb and ndr_id not in existing_ids:
            database.add_shipment_event(
                awb=awb,
                event_type="ndr_ingested",
                actor="system",
                detail=(
                    f"Ingested NDR {ndr_id} "
                    f"(reason: {record.get('reason_code') or 'unknown'})"
                ),
                metadata={
                    "ndr_id": ndr_id,
                    "attempt_no": record.get("attempt_no"),
                },
            )

    next_page = fetch_result.get("next_page")
    if next_page:
        # Sweep interrupted; preserve progress without advancing ndr_last_attempted_at.
        database.set_ingestion_state("ndr_next_page", str(next_page))
        database.set_ingestion_state("ndr_sweep_max_attempted", max_attempted)
    else:
        # Full sweep completed; advance watermark and clear sweep cursors.
        if max_attempted:
            database.set_ingestion_state("ndr_last_attempted_at", max_attempted)
        database.set_ingestion_state("ndr_initial_sync_completed", "true")
        database.set_ingestion_state("ndr_next_page", "")
        database.set_ingestion_state("ndr_sweep_since", "")
        database.set_ingestion_state("ndr_sweep_max_attempted", "")

    return {
        "inserted": upsert_stats["inserted"],
        "updated": upsert_stats["updated"],
        "pages_fetched": fetch_result["pages_fetched"],
        "next_page": next_page,
        "throttled_for_headroom": fetch_result["throttled_for_headroom"],
    }
