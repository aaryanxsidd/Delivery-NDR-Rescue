import logging
import threading

from app.config import settings
from app.services import outbox_service


logger = logging.getLogger(__name__)


class BackgroundWorker:
    """
    Single-process periodic worker for reminders and incremental NDR ingestion.

    Uses a daemon thread with an `Event` stop signal and reserves TMS
    rate-limit headroom so background ingestion never starves evaluation traffic.
    """

    def __init__(self, interval_seconds: int = 60):
        self.interval_seconds = interval_seconds
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._run_lock = threading.Lock()

    def run_once(self) -> dict:
        """Execute one reminder + incremental NDR ingestion cycle safely."""
        if not self._run_lock.acquire(blocking=False):
            return {"skipped": True}

        try:
            return outbox_service.process_worker_tick(
                worker_id="local-background-worker",
                max_pages=2,
                reserve_slots=12,
                include_ingestion=bool(settings.TMS_API_KEY),
            )
        finally:
            self._run_lock.release()

    def _loop(self):
        while not self._stop_event.is_set():
            try:
                self.run_once()
            except Exception:
                logger.exception("Background worker cycle failed")
            self._stop_event.wait(self.interval_seconds)

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name="ndr-background-worker",
            daemon=True,
        )
        self._thread.start()

    def stop(self):
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)


background_worker = BackgroundWorker()
