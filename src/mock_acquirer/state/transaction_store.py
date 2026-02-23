"""Thread-safe in-memory transaction ledger."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


@dataclass
class TransactionRecord:
    """An individual transaction record in the ledger."""

    transaction_id: str
    idempotency_key: str
    request_body: dict[str, Any]
    response_body: dict[str, Any]
    status: str
    attempt_number: int
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    was_actually_processed: bool = True


class TransactionStore:
    """Thread-safe append-only ledger of authorization transactions.

    Each transaction is recorded with its idempotency key so that
    duplicates and retries can be inspected via the admin API.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._records: list[TransactionRecord] = []

    # -----------------------------------------------------------------
    # Public API
    # -----------------------------------------------------------------

    def record(self, transaction: TransactionRecord) -> None:
        """Append a transaction record to the ledger."""
        with self._lock:
            self._records.append(transaction)

    def get_by_idempotency_key(self, key: str) -> list[TransactionRecord]:
        """Return all records that share the given idempotency key."""
        with self._lock:
            return [r for r in self._records if r.idempotency_key == key]

    def get_all(self) -> list[TransactionRecord]:
        """Return a snapshot of the full ledger."""
        with self._lock:
            return list(self._records)

    def clear(self) -> None:
        """Remove all records."""
        with self._lock:
            self._records.clear()
