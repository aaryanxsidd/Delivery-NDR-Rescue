
import logging
import time
import threading
from collections import deque
from datetime import datetime, timezone

import httpx

from app.config import settings


logger = logging.getLogger(__name__)


class RateLimiter:
    """Limit requests to a maximum number within a time window."""

    def __init__(self, max_requests=30, window_seconds=60, use_db: bool = False):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.use_db = use_db
        self.request_times = deque()
        self.lock = threading.Lock()

    def _try_db(self, reserve: int = 0) -> tuple[bool, float] | None:
        if not self.use_db:
            return None
        try:
            from app import database
            return database.try_acquire_tms_slot_db(
                max_requests=self.max_requests,
                window_seconds=self.window_seconds,
                reserve=reserve,
            )
        except Exception:
            return None

    def acquire(self):
        """Wait until a request is allowed."""

        while True:
            with self.lock:
                db_res = self._try_db(reserve=0)
                if db_res is not None:
                    acquired, wait_time = db_res
                    if acquired:
                        return
                else:
                    now = time.monotonic()

                    while (
                        self.request_times
                        and now - self.request_times[0] >= self.window_seconds
                    ):
                        self.request_times.popleft()

                    if len(self.request_times) < self.max_requests:
                        self.request_times.append(now)
                        return

                    wait_time = (
                        self.window_seconds
                        - (now - self.request_times[0])
                    )

            time.sleep(wait_time)

    def available_slots(self) -> int:
        """Return remaining request slots in the current window."""
        with self.lock:
            now = time.monotonic()
            while (
                self.request_times
                and now - self.request_times[0] >= self.window_seconds
            ):
                self.request_times.popleft()
            return max(0, self.max_requests - len(self.request_times))

    def try_acquire(self, reserve: int = 0) -> bool:
        """
        Acquire a slot only if more than `reserve` slots remain.

        Background polling uses `reserve > 0` so it never starves
        evaluation or live operator requests.
        """
        with self.lock:
            db_res = self._try_db(reserve=reserve)
            if db_res is not None:
                return db_res[0]

            now = time.monotonic()
            while (
                self.request_times
                and now - self.request_times[0] >= self.window_seconds
            ):
                self.request_times.popleft()

            remaining = self.max_requests - len(self.request_times)
            if remaining > reserve:
                self.request_times.append(now)
                return True
            return False

# One shared rate limiter for all TMSClient instances
_SHARED_RATE_LIMITER = RateLimiter(
    max_requests=30,
    window_seconds=60,
    use_db=True,
)

class TMSClient:
    """Client for communicating with the Dellivery TMS API."""

    def __init__(self, base_url=None, api_key=None):
        self.base_url = (
            base_url or settings.TMS_BASE_URL
        ).rstrip("/")

        self.api_key = (
            api_key if api_key is not None
            else settings.TMS_API_KEY
        )

        self.headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        self.rate_limiter = _SHARED_RATE_LIMITER

    def get_shipment(self, awb: str):
        """Fetch shipment details with retries and rate limiting."""

        if not self.api_key:
            raise ValueError("TMS API key is not configured.")

        url = f"{self.base_url}/v1/shipments/{awb}"
        max_attempts = 3

        for attempt in range(1, max_attempts + 1):
            self.rate_limiter.acquire()

            try:
                response = httpx.get(
                    url,
                    headers=self.headers,
                    timeout=15.0
                )

                if response.status_code == 429:
                    if attempt == max_attempts:
                        response.raise_for_status()

                    retry_after = response.headers.get("Retry-After", "1")

                    try:
                        wait_time = max(0, int(retry_after))
                    except ValueError:
                        wait_time = 2 ** (attempt - 1)

                    time.sleep(wait_time)


                    continue

                if response.status_code in (500, 502, 503, 504):
                    if attempt == max_attempts:
                        response.raise_for_status()

                    time.sleep(2 ** (attempt - 1))
                    continue

                response.raise_for_status()
                return response.json()

            except (httpx.TimeoutException, httpx.NetworkError):
                if attempt == max_attempts:
                    raise

                time.sleep(2 ** (attempt - 1))

    def get_ndr_by_awb(self, awb: str) -> dict | None:
        """Fetch a single NDR record by AWB via GET /v1/ndr?awb={awb}."""
        if not self.api_key:
            raise ValueError("TMS API key is not configured.")

        url = f"{self.base_url}/v1/ndr"
        params = {"awb": awb}
        max_attempts = 3

        for attempt in range(1, max_attempts + 1):
            self.rate_limiter.acquire()
            try:
                response = httpx.get(
                    url,
                    headers=self.headers,
                    params=params,
                    timeout=15.0,
                )
                if response.status_code == 429:
                    if attempt == max_attempts:
                        response.raise_for_status()
                    retry_after = response.headers.get("Retry-After", "1")
                    try:
                        wait_time = max(0, int(retry_after))
                    except ValueError:
                        wait_time = 2 ** (attempt - 1)
                    time.sleep(wait_time)
                    continue

                if response.status_code in (500, 502, 503, 504):
                    if attempt == max_attempts:
                        response.raise_for_status()
                    time.sleep(2 ** (attempt - 1))
                    continue

                response.raise_for_status()
                data = response.json()
                if not isinstance(data, dict):
                    return None
                records = data.get("data", data.get("ndrs", []))
                if isinstance(records, list) and records:
                    return records[0]
                return None
            except (httpx.TimeoutException, httpx.NetworkError):
                if attempt == max_attempts:
                    raise
                time.sleep(2 ** (attempt - 1))

    def get_all_ndrs(self, status="open"):
        """Fetch all NDR records using pagination and retries."""

        if not self.api_key:
            raise ValueError("TMS API key is not configured.")

        all_ndrs = []
        page = 1
        max_attempts = 4

        while page is not None:
            url = f"{self.base_url}/v1/ndr"

            params = {
                "status": status,
                "page": page,
                "per_page": 50
            }

            for attempt in range(1, max_attempts + 1):
                self.rate_limiter.acquire()

                try:
                    response = httpx.get(
                        url,
                        headers=self.headers,
                        params=params,
                        timeout=20.0
                    )

                    # Handle rate limiting.
                    if response.status_code == 429:
                        if attempt == max_attempts:
                            response.raise_for_status()

                        retry_after = response.headers.get(
                            "Retry-After", "2"
                        )

                        try:
                            wait_time = max(1, int(retry_after))
                        except ValueError:
                            wait_time = 2 ** attempt

                        logger.warning(
                            "TMS rate limit reached on page %s. Retrying in %s seconds.",
                            page,
                            wait_time,
                        )

                        time.sleep(wait_time)


                        continue

                    # Retry temporary TMS server errors.
                    if response.status_code in (500, 502, 503, 504):
                        if attempt == max_attempts:
                            response.raise_for_status()

                        wait_time = 2 ** (attempt - 1)

                        logger.warning(
                            "TMS page %s returned HTTP %s. Retry %s/%s in %s seconds.",
                            page,
                            response.status_code,
                            attempt,
                            max_attempts,
                            wait_time,
                        )

                        time.sleep(wait_time)


                        continue

                    response.raise_for_status()

                    data = response.json()

                    if not isinstance(data, dict):
                        raise ValueError(
                            f"Invalid TMS response on page {page}."
                        )

                    # Support both old and new TMS response formats.
                    records = data.get(
                        "data",
                        data.get("ndrs", [])
                    )

                    if not isinstance(records, list):
                        raise ValueError(
                            f"Invalid NDR records on page {page}."
                        )

                    all_ndrs.extend(records)

                    # Move to the next page.
                    page = data.get("next_page")

                    break

                except (httpx.TimeoutException, httpx.NetworkError):
                    if attempt == max_attempts:
                        raise

                    wait_time = 2 ** (attempt - 1)

                    logger.warning(
                        "Network error on TMS page %s. Retrying in %s seconds.",
                        page,
                        wait_time,
                    )

                    time.sleep(wait_time)



        return all_ndrs

    def get_ndrs_page(
        self,
        status: str = "open",
        page: int = 1,
        per_page: int = 50,
        updated_since: str | None = None,
        reserve_slots: int = 0,
    ) -> dict | None:
        """
        Fetch a single NDR page with retries.

        When `reserve_slots > 0`, atomically checks and acquires a rate-limit
        slot via `try_acquire(reserve=reserve_slots)` and returns `None` if
        headroom is insufficient (preventing starvation of live requests).
        """

        if not self.api_key:
            raise ValueError("TMS API key is not configured.")

        url = f"{self.base_url}/v1/ndr"
        params = {
            "status": status,
            "page": page,
            "per_page": per_page,
        }
        if updated_since:
            params["updated_since"] = updated_since

        max_attempts = 3
        for attempt in range(1, max_attempts + 1):
            if reserve_slots > 0:
                if not self.rate_limiter.try_acquire(reserve=reserve_slots):
                    return None
            else:
                self.rate_limiter.acquire()

            try:
                response = httpx.get(
                    url,
                    headers=self.headers,
                    params=params,
                    timeout=20.0,
                )

                if response.status_code == 429:
                    if attempt == max_attempts:
                        response.raise_for_status()
                    retry_after = response.headers.get("Retry-After", "2")
                    try:
                        wait_time = max(1, int(retry_after))
                    except ValueError:
                        wait_time = 2 ** attempt
                    time.sleep(wait_time)
                    continue

                if response.status_code in (500, 502, 503, 504):
                    if attempt == max_attempts:
                        response.raise_for_status()
                    time.sleep(2 ** (attempt - 1))
                    continue

                response.raise_for_status()
                data = response.json()
                if not isinstance(data, dict):
                    raise ValueError(f"Invalid TMS response on page {page}.")
                return data

            except (httpx.TimeoutException, httpx.NetworkError):
                if attempt == max_attempts:
                    raise
                time.sleep(2 ** (attempt - 1))

    def get_incremental_ndrs(
        self,
        since: str | None = None,
        start_page: int = 1,
        max_pages: int = 5,
        reserve_slots: int = 10,
        status: str = "open",
    ) -> dict:
        """
        Fetch NDRs incrementally without starving live evaluation requests.

        Uses atomic `try_acquire(reserve=reserve_slots)` inside `get_ndrs_page`
        and does not assume newest-first ordering across pages.
        """
        if not self.api_key:
            raise ValueError("TMS API key is not configured.")

        collected = []
        page = start_page
        pages_fetched = 0
        next_page = None
        throttled = False
        total_reported = None

        while page is not None and pages_fetched < max_pages:
            data = self.get_ndrs_page(
                status=status,
                page=page,
                per_page=50,
                updated_since=since,
                reserve_slots=reserve_slots,
            )
            if data is None:
                throttled = True
                break

            pages_fetched += 1
            if total_reported is None and data.get("total") is not None:
                try:
                    total_reported = int(data["total"])
                except (TypeError, ValueError):
                    pass

            records = data.get("data", data.get("ndrs", []))
            if not isinstance(records, list):
                raise ValueError(f"Invalid NDR records on page {page}.")

            if since:
                newer = [
                    r for r in records
                    if not r.get("attempted_at") or r.get("attempted_at") > since
                ]
                collected.extend(newer)
            else:
                collected.extend(records)

            next_page = data.get("next_page")
            page = next_page

        return {
            "records": collected,
            "pages_fetched": pages_fetched,
            "next_page": page if (throttled or pages_fetched >= max_pages) else None,
            "throttled_for_headroom": throttled,
            "total": total_reported,
        }

    @staticmethod
    def _parse_iso_timestamp(value) -> datetime | None:
        """Parse an ISO-8601 timestamp (including trailing Z and offsets) safely."""
        if not isinstance(value, str):
            return None
        raw = value.strip()
        if not raw:
            return None
        if raw.endswith(("Z", "z")):
            raw = raw[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt

    @staticmethod
    def classify_prepaid_state(shipment: dict | None) -> str:
        """
        Distinguish confirmed prepaid payment from pending payment link.

        Returns:
        - 'paid': payment_mode is 'prepaid'
        - 'pending_payment': payment_mode is 'prepaid_pending' AND payment_link is populated
        - 'unverified': anything else (including missing payment_link or COD)
        """
        if not isinstance(shipment, dict):
            return "unverified"
        mode = str(shipment.get("payment_mode") or "").strip().lower()
        if mode == "prepaid":
            return "paid"
        if mode == "prepaid_pending" and bool(str(shipment.get("payment_link") or "").strip()):
            return "pending_payment"
        return "unverified"

    def verify_write_outcome(
        self,
        awb: str,
        operation: str,
        expected: dict | None = None,
    ) -> bool:
        """
        Verify via `get_shipment` whether an ambiguous write actually succeeded.

        Returns True only when the TMS shipment state unambiguously reflects
        the expected outcome; returns False otherwise.
        """
        expected = expected or {}
        try:
            shipment = self.get_shipment(awb)
        except Exception:
            return False

        if not isinstance(shipment, dict):
            return False

        if operation == "prepaid":
            return self.classify_prepaid_state(shipment) in {"paid", "pending_payment"}

        if operation == "rto":
            status = str(shipment.get("status", "")).lower()
            return "rto" in status

        if operation == "address_update":
            addr = shipment.get("address") or {}
            return (
                bool(expected.get("pincode"))
                and addr.get("pincode") == expected.get("pincode")
                and (
                    not expected.get("line1")
                    or addr.get("line1") == expected.get("line1")
                )
            )

        if operation == "opt_out":
            return bool(shipment.get("opted_out") is True)

        if operation == "reattempt":
            target_date = expected.get("date")
            target_slot = expected.get("slot")
            after_ts = expected.get("after")
            status = str(shipment.get("status", "")).lower()

            if status in {"rto", "cancelled", "rto_marked"}:
                return False

            if (
                shipment.get("reattempt_date") == target_date
                and (not target_slot or shipment.get("reattempt_slot") == target_slot)
            ):
                return True

            # Live TMS uses `next_attempt`; require explicit date and slot match,
            # never merely a non-null `next_attempt`.
            next_attempt = shipment.get("next_attempt")
            if isinstance(next_attempt, dict):
                na_date = next_attempt.get("date")
                na_slot = next_attempt.get("slot")
                if (
                    target_date
                    and na_date == target_date
                    and (not target_slot or na_slot == target_slot)
                ):
                    return True

            after_dt = None
            if after_ts is not None:
                after_dt = self._parse_iso_timestamp(after_ts)
                if after_dt is None:
                    return False

            timeline = shipment.get("timeline") or []
            for ev in timeline:
                event_name = str(ev.get("event", "")).lower()
                if any(
                    bad in event_name
                    for bad in ("cancel", "fail", "rto", "ndr")
                ):
                    continue
                if "reattempt" not in event_name:
                    continue

                if after_dt is not None:
                    ev_dt = self._parse_iso_timestamp(ev.get("at"))
                    if ev_dt is None or ev_dt < after_dt:
                        continue

                detail = str(ev.get("detail", "")).lower()
                if (
                    target_date
                    and target_date in detail
                    and (not target_slot or target_slot.lower() in detail)
                ):
                    return True
            return False

        return False

    def _write_request(
        self,
        url: str,
        payload: dict,
        idempotency_key: str
    ):
        """Send a reliable, idempotent TMS write request."""

        if not self.api_key:
            raise ValueError("TMS API key is not configured.")

        if not idempotency_key:
            raise ValueError("An idempotency key is required.")

        request_headers = {
            **self.headers,
            "Idempotency-Key": idempotency_key
        }

        max_attempts = 3

        for attempt in range(1, max_attempts + 1):
            self.rate_limiter.acquire()

            try:
                response = httpx.post(
                    url,
                    headers=request_headers,
                    json=payload,
                    timeout=15.0
                )

                if response.status_code == 429:
                    if attempt == max_attempts:
                        response.raise_for_status()

                    retry_after = response.headers.get("Retry-After", "1")

                    try:
                        wait_time = max(0, int(retry_after))
                    except ValueError:
                        wait_time = 2 ** (attempt - 1)

                    time.sleep(wait_time)


                    continue

                if response.status_code in (500, 502, 503, 504):
                    if attempt == max_attempts:
                        response.raise_for_status()

                    time.sleep(2 ** (attempt - 1))
                    continue

                if response.status_code >= 400:
                    raise RuntimeError(
                        f"TMS request failed with HTTP "
                        f"{response.status_code}: {response.text}"
                    )

                response.raise_for_status()
                return response.json()

            except (httpx.TimeoutException, httpx.NetworkError):
                if attempt == max_attempts:
                    raise

                time.sleep(2 ** (attempt - 1))

    def reattempt_shipment(
        self,
        awb: str,
        date: str,
        slot: str,
        note: str,
        idempotency_key: str
    ):
        """Schedule a delivery reattempt safely."""

        url = f"{self.base_url}/v1/shipments/{awb}/reattempt"

        payload = {
            "date": date,
            "slot": slot,
            "note": note
        }

        return self._write_request(
            url=url,
            payload=payload,
            idempotency_key=idempotency_key
        )

    def update_address(
        self,
        awb: str,
        line1: str,
        landmark: str,
        city: str,
        pincode: str,
        idempotency_key: str
    ):
        """Update the delivery address for a shipment."""

        url = f"{self.base_url}/v1/shipments/{awb}/address"

        payload = {
            "line1": line1,
            "landmark": landmark,
            "city": city,
            "pincode": pincode
        }

        return self._write_request(
            url=url,
            payload=payload,
            idempotency_key=idempotency_key
        )

    def convert_to_prepaid(
        self,
        awb: str,
        idempotency_key: str
    ):
        """Convert a shipment from COD to prepaid."""

        url = f"{self.base_url}/v1/shipments/{awb}/payment-mode"

        payload = {
            "mode": "prepaid"
        }

        return self._write_request(
            url=url,
            payload=payload,
            idempotency_key=idempotency_key
        )

    def mark_rto(
        self,
        awb: str,
        reason: str,
        idempotency_key: str
    ):
        """Mark a shipment for Return to Origin."""

        url = f"{self.base_url}/v1/shipments/{awb}/rto"

        payload = {
            "reason": reason
        }

        return self._write_request(
            url=url,
            payload=payload,
            idempotency_key=idempotency_key
        )

    def opt_out_customer(
        self,
        awb: str,
        idempotency_key: str
    ):
        """Register a customer's request to stop further messages."""

        url = f"{self.base_url}/v1/shipments/{awb}/opt-out"

        payload = {}

        return self._write_request(
            url=url,
            payload=payload,
            idempotency_key=idempotency_key
        )

    def check_pincode_serviceability(self, pincode: str):
        """Check whether a pincode is serviceable through TMS."""

        if not pincode.isdigit() or len(pincode) != 6:
            raise ValueError("Pincode must contain exactly 6 digits.")

        if not self.api_key:
            raise ValueError("TMS API key is not configured.")

        url = f"{self.base_url}/v1/pincodes/{pincode}"
        max_attempts = 3

        for attempt in range(1, max_attempts + 1):
            self.rate_limiter.acquire()

            try:
                response = httpx.get(
                    url,
                    headers=self.headers,
                    timeout=15.0
                )

                if response.status_code == 429:
                    if attempt == max_attempts:
                        response.raise_for_status()

                    retry_after = response.headers.get("Retry-After", "1")

                    try:
                        wait_time = max(0, int(retry_after))
                    except ValueError:
                        wait_time = 2 ** (attempt - 1)

                    time.sleep(wait_time)


                    continue

                if response.status_code in (500, 502, 503, 504):
                    if attempt == max_attempts:
                        response.raise_for_status()

                    time.sleep(2 ** (attempt - 1))
                    continue

                response.raise_for_status()
                return response.json()

            except (httpx.TimeoutException, httpx.NetworkError):
                if attempt == max_attempts:
                    raise

                time.sleep(2 ** (attempt - 1))
