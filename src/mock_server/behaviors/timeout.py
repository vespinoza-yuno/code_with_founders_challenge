"""Timeout behavior simulation for the mock payment server.

Supports four scenarios:
- never_reached: the request hangs indefinitely (server never responds).
- response_lost: the payment IS created and AUTHORIZED in state, but the
  HTTP response is delayed beyond the client's timeout window. This is the
  critical "double-charge" scenario where the acquirer processed the charge
  but the gateway never received the acknowledgement.
- still_processing: the response is delayed by delay_ms (e.g., 15 seconds
  when the client timeout is 10 seconds).
- multiple_timeouts: the first N requests (fail_count) timeout, then the
  next request succeeds normally.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from ..models.payment import (
    PaymentRecord,
    PaymentStatus,
    PaymentSubStatus,
    TransactionRecord,
    now_iso,
)
from ..state import ServerState


async def apply_timeout_behavior(
    config: dict[str, Any],
    state: ServerState,
    payment_id: str,
    request_body: dict[str, Any],
) -> dict[str, Any] | None:
    """Apply the configured timeout behaviour.

    Returns a dict with ``{"timeout": True}`` if the response should be
    suppressed (i.e., the client will see a timeout).  Returns ``None`` if
    the request should proceed normally (e.g., after ``fail_count`` exhausted
    in ``multiple_timeouts``).
    """
    scenario = config.get("scenario", "normal")
    delay_ms = config.get("delay_ms", 15000)

    if scenario == "never_reached":
        # Hang forever — the payment is never created
        await asyncio.sleep(999999)
        # Unreachable, but keeps the type checker happy
        return {"timeout": True}

    if scenario == "response_lost":
        # Critical scenario: create the payment as AUTHORIZED in state
        # *before* we delay.  The client will timeout, but the payment
        # really exists.
        record = _build_authorized_record(payment_id, request_body, config)
        await state.create_payment(record)

        # Now delay beyond the client timeout
        delay_seconds = delay_ms / 1000.0
        await asyncio.sleep(delay_seconds)
        # By the time we return, the client has already timed out.
        return {"timeout": True, "payment_id": payment_id}

    if scenario == "still_processing":
        # Delay the entire response (payment is NOT yet created)
        delay_seconds = delay_ms / 1000.0
        await asyncio.sleep(delay_seconds)
        # After the delay we fall through to normal processing — but the
        # client will already have given up.
        return {"timeout": True}

    if scenario == "multiple_timeouts":
        fail_count = config.get("fail_count", 3)
        counter = state.increment_counter("timeout")
        if counter <= fail_count:
            delay_seconds = delay_ms / 1000.0
            await asyncio.sleep(delay_seconds)
            return {"timeout": True}
        # After fail_count exhausted, proceed normally
        return None

    # Unknown or "normal" — no timeout behaviour
    return None


def _build_authorized_record(
    payment_id: str,
    request_body: dict[str, Any],
    config: dict[str, Any],
) -> PaymentRecord:
    """Construct an AUTHORIZED PaymentRecord from the request body."""
    success = config.get("success_response", {})
    auth_code = success.get("authorization_code", "AUTH-MOCK-001")
    timestamp = now_iso()
    txn_id = str(uuid.uuid4())

    return PaymentRecord(
        id=payment_id,
        status=PaymentStatus.AUTHORIZED,
        sub_status=PaymentSubStatus.AUTHORIZED,
        amount=request_body.get("amount", "0"),
        currency=request_body.get("currency", "USD"),
        authorization_code=auth_code,
        created_at=timestamp,
        idempotency_key=request_body.get("idempotency_key"),
        merchant_reference=request_body.get("merchant_reference"),
        payment_method=request_body.get("payment_method", {}),
        customer=request_body.get("customer"),
        description=request_body.get("description"),
        account_id=request_body.get("account_id"),
        transactions=[
            TransactionRecord(
                id=txn_id,
                type="PURCHASE",
                status="AUTHORIZED",
                amount=request_body.get("amount", "0"),
                currency=request_body.get("currency", "USD"),
                created_at=timestamp,
            )
        ],
    )
