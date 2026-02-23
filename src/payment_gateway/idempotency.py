"""Idempotency key generation for payment requests."""

from __future__ import annotations

import uuid


def generate_idempotency_key() -> str:
    """Generate a unique idempotency key (UUID v4)."""
    return str(uuid.uuid4())
