"""Thread-safe in-memory idempotency key store."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


@dataclass
class IdempotencyEntry:
    """A single idempotency record."""

    key: str
    request_hash: str
    response: dict[str, Any]
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    access_count: int = 0


class IdempotencyStore:
    """Thread-safe store for idempotency key entries.

    Keyed by the idempotency key string.  Every read bumps the
    ``access_count`` so tests can assert replay behaviour.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[str, IdempotencyEntry] = {}

    # -----------------------------------------------------------------
    # Public API
    # -----------------------------------------------------------------

    def check_and_store(
        self,
        key: str,
        request_hash: str,
        response: dict[str, Any],
    ) -> IdempotencyEntry | None:
        """Atomically check for an existing entry and store a new one.

        Returns the *existing* entry if the key was already present,
        otherwise stores a new entry and returns ``None``.
        """
        with self._lock:
            existing = self._entries.get(key)
            if existing is not None:
                existing.access_count += 1
                return existing
            self._entries[key] = IdempotencyEntry(
                key=key,
                request_hash=request_hash,
                response=response,
            )
            return None

    def get(self, key: str) -> IdempotencyEntry | None:
        """Retrieve an entry by its idempotency key (without incrementing access_count)."""
        with self._lock:
            return self._entries.get(key)

    def get_all(self) -> list[IdempotencyEntry]:
        """Return a snapshot of all stored entries."""
        with self._lock:
            return list(self._entries.values())

    def clear(self) -> None:
        """Remove all entries."""
        with self._lock:
            self._entries.clear()
