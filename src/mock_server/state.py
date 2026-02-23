"""Thread-safe in-memory state store for the mock payment server.

Implemented as a singleton so all routes and behaviors share a single source of truth.
Uses asyncio.Lock for concurrency safety — no threading primitives required.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from .models.payment import PaymentRecord, PaymentStatus, PaymentSubStatus, now_iso


class ServerState:
    """In-memory state store holding payments, idempotency cache, request log, and config."""

    _instance: ServerState | None = None

    def __new__(cls) -> ServerState:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self) -> None:
        if self._initialized:
            return
        self._initialized = True
        self._state_lock = asyncio.Lock()
        self._init_stores()

    def _init_stores(self) -> None:
        """Initialize or reinitialize all data stores."""
        self.payments: dict[str, PaymentRecord] = {}
        self.idempotency_store: dict[str, dict[str, Any]] = {}
        self.request_log: list[dict[str, Any]] = []
        self.webhook_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.webhook_deliveries: list[dict[str, Any]] = []
        self.scenario_config: dict[str, Any] = _default_config()
        self.locks: dict[str, asyncio.Lock] = {}
        self.payment_locks: dict[str, asyncio.Lock] = {}
        # Counter used by behaviors that track per-scenario call counts
        self.request_counters: dict[str, int] = {}

    async def reset(self) -> None:
        """Clear all state back to pristine defaults.

        Drains the webhook queue instead of replacing it so the background
        delivery task (which holds a reference to the queue) keeps working.
        """
        async with self._state_lock:
            # Drain the existing webhook queue
            old_queue = self.webhook_queue
            self._init_stores()
            # Restore the original queue object (drained) so the delivery task
            # doesn't lose its reference
            self.webhook_queue = old_queue
            while not old_queue.empty():
                try:
                    old_queue.get_nowait()
                    old_queue.task_done()
                except asyncio.QueueEmpty:
                    break

    # ------------------------------------------------------------------
    # Payment helpers
    # ------------------------------------------------------------------

    async def get_payment(self, payment_id: str) -> PaymentRecord | None:
        """Return a payment record by ID, or None if not found."""
        return self.payments.get(payment_id)

    async def create_payment(self, record: PaymentRecord) -> PaymentRecord:
        """Insert a new payment record into the store."""
        self.payments[record.id] = record
        return record

    async def update_payment_status(
        self,
        payment_id: str,
        status: PaymentStatus,
        sub_status: PaymentSubStatus,
    ) -> PaymentRecord | None:
        """Update the status/sub_status of an existing payment and return it."""
        record = self.payments.get(payment_id)
        if record is None:
            return None
        record.status = status
        record.sub_status = sub_status
        record.updated_at = now_iso()
        return record

    # ------------------------------------------------------------------
    # Request log helpers
    # ------------------------------------------------------------------

    async def log_request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> None:
        """Append a request entry to the ordered log."""
        entry: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "method": method,
            "path": path,
            "idempotency_key": idempotency_key,
        }
        if body is not None:
            entry["body"] = body
        if headers is not None:
            entry["headers"] = headers
        self.request_log.append(entry)

    async def get_request_count(self, path: str | None = None) -> int:
        """Return the number of logged requests, optionally filtered by path."""
        if path is None:
            return len(self.request_log)
        return sum(1 for r in self.request_log if r.get("path") == path)

    # ------------------------------------------------------------------
    # Idempotency lock helpers
    # ------------------------------------------------------------------

    async def get_or_create_lock(self, key: str) -> asyncio.Lock:
        """Return the asyncio.Lock for a given idempotency key, creating if needed."""
        async with self._state_lock:
            if key not in self.locks:
                self.locks[key] = asyncio.Lock()
            return self.locks[key]

    async def get_or_create_payment_lock(self, payment_id: str) -> asyncio.Lock:
        """Return a per-payment asyncio.Lock for serializing state transitions."""
        async with self._state_lock:
            if payment_id not in self.payment_locks:
                self.payment_locks[payment_id] = asyncio.Lock()
            return self.payment_locks[payment_id]

    # ------------------------------------------------------------------
    # Scenario counter helpers (used by intermittent / multiple_timeouts)
    # ------------------------------------------------------------------

    def increment_counter(self, key: str = "default") -> int:
        """Increment and return the counter for the given key."""
        self.request_counters[key] = self.request_counters.get(key, 0) + 1
        return self.request_counters[key]

    def get_counter(self, key: str = "default") -> int:
        """Return the current counter value for the given key."""
        return self.request_counters.get(key, 0)


def get_state() -> ServerState:
    """Return the global ServerState singleton."""
    return ServerState()


def _default_config() -> dict[str, Any]:
    """Return the default scenario configuration."""
    return {
        "scenario": "normal",
        "delay_ms": 0,
        "fail_count": 0,
        "success_response": {
            "status": "AUTHORIZED",
            "authorization_code": "AUTH-MOCK-001",
        },
        "idempotency_enabled": True,
        "webhook_url": None,
        "webhook_delay_ms": 0,
        "rate_limit_threshold": 100,
        "state_transition_validation": True,
        "force_status": None,
        "decline_code": None,
        "idempotency_ttl_seconds": None,
        "webhook_sink_fail_count": 0,
    }
