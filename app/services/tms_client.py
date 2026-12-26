
import time
import threading
from collections import deque

import httpx

from app.config import settings


class RateLimiter:
    """Limit requests to a maximum number within a time window."""

    def __init__(self, max_requests=30, window_seconds=60):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.request_times = deque()
        self.lock = threading.Lock()

    def acquire(self):
        """Wait until a request is allowed."""

        while True:
            with self.lock:
                now = time.monotonic()

                # Remove expired request timestamps
                while (
                    self.request_times
                    and now - self.request_times[0] >= self.window_seconds
                ):
                    self.request_times.popleft()

                # Allow the request if under the limit
                if len(self.request_times) < self.max_requests:
                    self.request_times.append(now)
                    return

                wait_time = (
                    self.window_seconds
                    - (now - self.request_times[0])
                )

            time.sleep(wait_time)


class TMSClient:
    """Client for communicating with the Dellivery TMS API."""

    def __init__(self):
        self.base_url = settings.TMS_BASE_URL.rstrip("/")
        self.api_key = settings.TMS_API_KEY

        self.headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        self.rate_limiter = RateLimiter(
            max_requests=30,
            window_seconds=60
        )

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

                # Handle rate limiting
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

                # Handle temporary server errors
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

    def get_all_ndrs(self, status="open"):
        """Fetch all NDR records using pagination and retries."""

        if not self.api_key:
            raise ValueError("TMS API key is not configured.")

        all_ndrs = []
        page = 1

        while page is not None:

            url = f"{self.base_url}/v1/ndr"

            params = {
                "status": status,
                "page": page,
                "per_page": 50
            }

            max_attempts = 3

            for attempt in range(1, max_attempts + 1):

                self.rate_limiter.acquire()

                try:
                    response = httpx.get(
                        url,
                        headers=self.headers,
                        params=params,
                        timeout=15.0
                    )

                    # Handle rate limiting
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

                    # Handle temporary server errors
                    if response.status_code in (500, 502, 503, 504):

                        if attempt == max_attempts:
                            response.raise_for_status()

                        time.sleep(2 ** (attempt - 1))
                        continue

                    response.raise_for_status()

                    data = response.json()

                    # Add records from the current page
                    all_ndrs.extend(data.get("ndrs", []))

                    # Move to the next page
                    page = data.get("next_page")

                    break

                except (httpx.TimeoutException, httpx.NetworkError):

                    if attempt == max_attempts:
                        raise

                    time.sleep(2 ** (attempt - 1))

        return all_ndrs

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

        # Reuse the same key for every retry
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

                # Handle rate limiting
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

                # Handle temporary server errors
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

                    retry_after = response.headers.get(
                        "Retry-After", "1"
                    )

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
