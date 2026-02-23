"""Thread-safe in-memory storage for received webhook payloads."""

from __future__ import annotations

import threading
from datetime import UTC, datetime


class WebhookStore:
    """Thread-safe store that accumulates webhook payloads in memory.

    The store also supports a *failure mode*: when enabled, the HTTP layer
    should reject incoming webhooks with a 500 status code so that the
    retry behaviour of the sender can be exercised.
    """

    def __init__(self) -> None:
        self._webhooks: list[dict] = []
        self._lock = threading.Lock()
        self._failure_mode: bool = False  # When True, return 500 for incoming webhooks
        self._failure_count: int = 0  # Track how many times we returned 500

    # ------------------------------------------------------------------
    # Webhook CRUD
    # ------------------------------------------------------------------

    def add(self, webhook: dict) -> None:
        """Append a webhook payload and stamp it with ``received_at``."""
        with self._lock:
            webhook["received_at"] = datetime.now(UTC).isoformat()
            self._webhooks.append(webhook)

    def get_all(self) -> list[dict]:
        """Return a shallow copy of every stored webhook."""
        with self._lock:
            return list(self._webhooks)

    def get_by_idempotency_key(self, key: str) -> list[dict]:
        """Return all webhooks whose ``idempotency_key`` matches *key*."""
        with self._lock:
            return [w for w in self._webhooks if w.get("idempotency_key") == key]

    def get_by_event_id(self, event_id: str) -> list[dict]:
        """Return all webhooks whose ``event_id`` matches *event_id*."""
        with self._lock:
            return [w for w in self._webhooks if w.get("event_id") == event_id]

    def count(self) -> int:
        """Return the total number of stored webhooks."""
        with self._lock:
            return len(self._webhooks)

    # ------------------------------------------------------------------
    # Failure-mode helpers
    # ------------------------------------------------------------------

    def set_failure_mode(self, enabled: bool) -> None:
        """Enable or disable failure mode and reset the failure counter."""
        with self._lock:
            self._failure_mode = enabled
            self._failure_count = 0

    def is_failure_mode(self) -> bool:
        """Return ``True`` when the store is in failure mode."""
        with self._lock:
            return self._failure_mode

    def increment_failure_count(self) -> int:
        """Bump the failure counter by one and return the new value."""
        with self._lock:
            self._failure_count += 1
            return self._failure_count

    def get_failure_count(self) -> int:
        """Return how many times a 500 was returned while in failure mode."""
        with self._lock:
            return self._failure_count

    # ------------------------------------------------------------------
    # Housekeeping
    # ------------------------------------------------------------------

    def clear(self) -> None:
        """Wipe all stored webhooks and reset failure-mode state."""
        with self._lock:
            self._webhooks.clear()
            self._failure_mode = False
            self._failure_count = 0
