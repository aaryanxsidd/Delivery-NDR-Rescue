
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

                # Remove requests outside the current time window
                while (
                    self.request_times
                    and now - self.request_times[0] >= self.window_seconds
                ):
                    self.request_times.popleft()

                # Allow request if below the limit
                if len(self.request_times) < self.max_requests:
                    self.request_times.append(now)
                    return

                # Calculate waiting time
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

        # Allow a maximum of 30 requests per 60 seconds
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

            # Check rate limit before every HTTP request
            self.rate_limiter.acquire()

            try:
                response = httpx.get(
                    url,
                    headers=self.headers,
                    timeout=15.0
                )

                # Retry temporary server errors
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
        """Fetch all NDR records using pagination."""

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

            # Check rate limit before every HTTP request
            self.rate_limiter.acquire()

            response = httpx.get(
                url,
                headers=self.headers,
                params=params,
                timeout=15.0
            )

            response.raise_for_status()

            data = response.json()

            # Add records from the current page
            all_ndrs.extend(data.get("ndrs", []))

            # Move to the next page, or stop when it is null
            page = data.get("next_page")

        return all_ndrs
