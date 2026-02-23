"""Idempotency enforcement for the mock payment server.

Each idempotency key is protected by its own asyncio.Lock so that
concurrent submissions of the same key are serialised correctly —
preventing the race condition where two in-flight requests both see
"key is new" and both create a payment.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from ..models.payment import now_iso
from ..state import ServerState


class IdempotencyConflictError(Exception):
    """Raised when the idempotency key exists but the payload hash differs."""

    def __init__(self, key: str) -> None:
        self.key = key
        super().__init__(
            f"Idempotency key '{key}' has already been used with a different request payload"
        )


def _payload_hash(payload: dict[str, Any]) -> str:
    """Produce a deterministic SHA-256 hex digest of the payload.

    The idempotency_key field is excluded from the hash so that the same
    key can be compared purely on the meaningful request fields.
    """
    clean = {k: v for k, v in payload.items() if k != "idempotency_key"}
    canonical = json.dumps(clean, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


async def check_idempotency(
    key: str,
    payload: dict[str, Any],
    state: ServerState,
) -> dict[str, Any] | None:
    """Check whether an idempotency key has been seen before.

    This function must be called **inside** the per-key lock obtained from
    ``state.get_or_create_lock(key)``.

    Returns:
        The cached response dict if the key was seen with the same payload.
        ``None`` if the key is new.

    Raises:
        IdempotencyConflictError: if the key exists but the payload differs.
    """
    entry = state.idempotency_store.get(key)
    if entry is None:
        return None

    incoming_hash = _payload_hash(payload)
    if entry["payload_hash"] == incoming_hash:
        # Replay the cached response (idempotent success)
        return entry["response"]

    # Same key, different payload — conflict
    raise IdempotencyConflictError(key)


async def store_idempotency(
    key: str,
    payload: dict[str, Any],
    response: dict[str, Any],
    state: ServerState,
) -> None:
    """Persist the response for a given idempotency key.

    Must be called **inside** the per-key lock.
    """
    state.idempotency_store[key] = {
        "response": response,
        "payload_hash": _payload_hash(payload),
        "created_at": now_iso(),
    }
