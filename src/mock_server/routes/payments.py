"""Payment CRUD endpoints.

POST /v1/payments — create a new payment (with scenario-driven behaviour).
GET  /v1/payments/{payment_id} — retrieve a payment by ID.
POST /v1/payments/{payment_id}/refund — refund a payment.
POST /v1/payments/{payment_id}/capture — capture an authorized payment.
POST /v1/payments/{payment_id}/cancel — cancel/void an authorized payment.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..behaviors.idempotency import (
    IdempotencyConflictError,
    check_idempotency,
    store_idempotency,
)
from ..behaviors.intermittent import IntermittentFailure, apply_intermittent_behavior
from ..behaviors.rate_limit import RateLimitExceeded, apply_rate_limit
from ..models.payment import (
    PaymentRecord,
    PaymentRequest,
    PaymentResponse,
    PaymentStatus,
    PaymentSubStatus,
    TransactionRecord,
    now_iso,
)
from ..models.webhook import WebhookPayload
from ..state import ServerState, get_state

router = APIRouter(prefix="/v1", tags=["payments"])


# ------------------------------------------------------------------
# POST /v1/payments
# ------------------------------------------------------------------

@router.post("/payments", response_model=PaymentResponse, status_code=200)
async def create_payment(
    body: PaymentRequest,
    request: Request,
    state: ServerState = Depends(get_state),
) -> PaymentResponse:
    """Create a payment, subject to the currently configured scenario."""

    config = state.scenario_config
    payment_id = str(uuid.uuid4())
    body_dict = body.model_dump()

    # 1. Log the incoming request
    await state.log_request(
        method="POST",
        path="/v1/payments",
        body=body_dict,
        idempotency_key=body.idempotency_key,
    )

    # 2. Validate idempotency key format if provided
    if body.idempotency_key is not None:
        if body.idempotency_key == "":
            raise HTTPException(status_code=400, detail="Idempotency key must not be empty")
        if len(body.idempotency_key) > 256:
            raise HTTPException(
                status_code=400,
                detail="Idempotency key must not exceed 256 characters",
            )

    # 3. Generate server-side key if not provided
    if body.idempotency_key is None:
        body.idempotency_key = f"srv-{uuid.uuid4().hex}"
        body_dict["idempotency_key"] = body.idempotency_key

    scenario = config.get("scenario", "normal")

    # 4. Handle timeout scenarios BEFORE acquiring idempotency lock
    #    This prevents lock contention from sleeping coroutines.

    if scenario == "never_reached":
        # Hang indefinitely — payment is never created
        delay_ms = config.get("delay_ms", 15000)
        await asyncio.sleep(delay_ms / 1000.0)
        raise HTTPException(status_code=504, detail="Gateway timeout (simulated)")

    if scenario == "multiple_timeouts":
        fail_count = config.get("fail_count", 3)
        counter = state.increment_counter("timeout")
        if counter <= fail_count:
            delay_ms = config.get("delay_ms", 15000)
            await asyncio.sleep(delay_ms / 1000.0)
            raise HTTPException(status_code=504, detail="Gateway timeout (simulated)")
        # Past fail_count: fall through to normal processing

    if scenario == "still_processing":
        # Check idempotency FIRST — if cached, return immediately (no delay)
        # This ensures retries that arrive while the original is "still processing"
        # get the cached response as soon as it's available.
        if config.get("idempotency_enabled", True) and body.idempotency_key:
            scoped_key = body.idempotency_key
            if body.account_id:
                scoped_key = f"{body.account_id}:{body.idempotency_key}"
            lock = await state.get_or_create_lock(scoped_key)
            async with lock:
                try:
                    cached = await check_idempotency(scoped_key, body_dict, state, config)
                except IdempotencyConflictError as exc:
                    raise HTTPException(status_code=409, detail=str(exc)) from exc
                if cached is not None:
                    return PaymentResponse(**cached)
        # No cache hit — apply delay then fall through to normal processing
        delay_ms = config.get("delay_ms", 15000)
        await asyncio.sleep(delay_ms / 1000.0)

    # 5. Response lost: create payment, store idempotency, then delay
    if scenario == "response_lost":
        return await _handle_response_lost(body, body_dict, payment_id, config, state)

    # 6. Normal / intermittent path with idempotency
    if config.get("idempotency_enabled", True) and body.idempotency_key:
        scoped_key = body.idempotency_key
        if body.account_id:
            scoped_key = f"{body.account_id}:{body.idempotency_key}"
        lock = await state.get_or_create_lock(scoped_key)
        async with lock:
            return await _process_payment_under_lock(
                body, body_dict, payment_id, config, state, scoped_key,
            )
    else:
        return await _process_payment(body, body_dict, payment_id, config, state)


# ------------------------------------------------------------------
# Response-lost scenario handler
# ------------------------------------------------------------------

async def _handle_response_lost(
    body: PaymentRequest,
    body_dict: dict[str, Any],
    payment_id: str,
    config: dict[str, Any],
    state: ServerState,
) -> PaymentResponse:
    """Handle response_lost: create payment + store idempotency, then delay.

    The payment is created and the idempotency mapping is stored BEFORE
    the sleep so that retries arriving while we sleep will find the
    cached response and not create a duplicate.
    """
    delay_ms = config.get("delay_ms", 15000)
    idem_key = body.idempotency_key
    scoped_key = idem_key
    if idem_key and body.account_id:
        scoped_key = f"{body.account_id}:{idem_key}"

    record: PaymentRecord | None = None

    if idem_key and config.get("idempotency_enabled", True):
        lock = await state.get_or_create_lock(scoped_key)
        async with lock:
            # Check if already processed (e.g., from a previous response_lost + retry)
            try:
                cached = await check_idempotency(scoped_key, body_dict, state, config)
            except IdempotencyConflictError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

            if cached is not None:
                return PaymentResponse(**cached)

            # Create the payment
            record = _build_payment_record(body, payment_id, config)
            await state.create_payment(record)

            # Store idempotency mapping immediately (before the sleep)
            await store_idempotency(
                scoped_key, body_dict, record.to_response().model_dump(), state,
            )

            # Queue webhook
            await _queue_payment_webhook(config, state, record)
    else:
        record = _build_payment_record(body, payment_id, config)
        await state.create_payment(record)
        await _queue_payment_webhook(config, state, record)

    # Sleep OUTSIDE the lock — client will timeout but the payment
    # and idempotency mapping already exist for retries to find
    await asyncio.sleep(delay_ms / 1000.0)

    return record.to_response()


# ------------------------------------------------------------------
# Idempotency-locked processing
# ------------------------------------------------------------------

async def _process_payment_under_lock(
    body: PaymentRequest,
    body_dict: dict[str, Any],
    payment_id: str,
    config: dict[str, Any],
    state: ServerState,
    scoped_key: str | None = None,
) -> PaymentResponse:
    """Process a payment while holding the per-idempotency-key lock."""
    assert body.idempotency_key is not None
    effective_key = scoped_key or body.idempotency_key

    try:
        cached = await check_idempotency(effective_key, body_dict, state, config)
    except IdempotencyConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    if cached is not None:
        return PaymentResponse(**cached)

    response = await _process_payment(body, body_dict, payment_id, config, state)

    # Store the response for future idempotent replays
    await store_idempotency(
        effective_key,
        body_dict,
        response.model_dump(),
        state,
    )
    return response


async def _process_payment(
    body: PaymentRequest,
    body_dict: dict[str, Any],
    payment_id: str,
    config: dict[str, Any],
    state: ServerState,
) -> PaymentResponse:
    """Core payment processing: apply behaviours then create payment.

    Timeout scenarios are handled upstream (in create_payment) before the
    idempotency lock is acquired.  This function handles rate-limiting,
    intermittent failures, and the normal success path.
    """

    # --- Rate limit check ------------------------------------------------
    try:
        await apply_rate_limit(config, state)
    except RateLimitExceeded as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc

    # --- Intermittent failure scenarios ------------------------------------
    try:
        await apply_intermittent_behavior(config, state, payment_id)
    except IntermittentFailure as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    # --- Normal / success path --------------------------------------------
    return await _create_authorized_payment(body, body_dict, payment_id, config, state)


async def _create_authorized_payment(
    body: PaymentRequest,
    body_dict: dict[str, Any],
    payment_id: str,
    config: dict[str, Any],
    state: ServerState,
) -> PaymentResponse:
    """Create the payment in the configured state and queue a webhook."""
    record = _build_payment_record(body, payment_id, config)
    await state.create_payment(record)

    # Queue webhook if a target URL is configured
    await _queue_payment_webhook(config, state, record)

    return record.to_response()


# ------------------------------------------------------------------
# GET /v1/payments/{payment_id}
# ------------------------------------------------------------------

@router.get("/payments/{payment_id}", response_model=PaymentResponse)
async def get_payment(
    payment_id: str,
    state: ServerState = Depends(get_state),
) -> PaymentResponse:
    """Retrieve a payment by ID."""
    await state.log_request(method="GET", path=f"/v1/payments/{payment_id}")
    record = await state.get_payment(payment_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"Payment {payment_id} not found")
    return record.to_response()


# ------------------------------------------------------------------
# POST /v1/payments/{payment_id}/refund
# ------------------------------------------------------------------

@router.post("/payments/{payment_id}/refund", response_model=PaymentResponse)
async def refund_payment(
    payment_id: str,
    state: ServerState = Depends(get_state),
) -> PaymentResponse:
    """Refund a payment. Valid from AUTHORIZED or CAPTURED status."""
    return await _transition_payment(
        payment_id=payment_id,
        new_status=PaymentStatus.REFUNDED,
        new_sub_status=PaymentSubStatus.REFUNDED,
        txn_type="REFUND",
        state=state,
    )


# ------------------------------------------------------------------
# POST /v1/payments/{payment_id}/capture
# ------------------------------------------------------------------

@router.post("/payments/{payment_id}/capture", response_model=PaymentResponse)
async def capture_payment(
    payment_id: str,
    state: ServerState = Depends(get_state),
) -> PaymentResponse:
    """Capture an authorized payment (status → CAPTURED)."""
    return await _transition_payment(
        payment_id=payment_id,
        new_status=PaymentStatus.CAPTURED,
        new_sub_status=PaymentSubStatus.CAPTURED,
        txn_type="CAPTURE",
        state=state,
    )


# ------------------------------------------------------------------
# POST /v1/payments/{payment_id}/cancel
# ------------------------------------------------------------------

@router.post("/payments/{payment_id}/cancel", response_model=PaymentResponse)
async def cancel_payment(
    payment_id: str,
    state: ServerState = Depends(get_state),
) -> PaymentResponse:
    """Cancel/void an authorized payment."""
    return await _transition_payment(
        payment_id=payment_id,
        new_status=PaymentStatus.CANCELED,
        new_sub_status=PaymentSubStatus.CANCELED,
        txn_type="CANCEL",
        state=state,
    )


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

def _build_payment_record(
    body: PaymentRequest,
    payment_id: str,
    config: dict[str, Any],
) -> PaymentRecord:
    """Build a PaymentRecord from the request body and config."""
    force_status = config.get("force_status")
    success = config.get("success_response", {})
    target_status_str = force_status or success.get("status", "AUTHORIZED")
    auth_code = success.get("authorization_code", "AUTH-MOCK-001")
    decline_code = config.get("decline_code")

    # Map the string status to enum
    try:
        target_status = PaymentStatus(target_status_str)
    except ValueError:
        target_status = PaymentStatus.AUTHORIZED

    # Determine sub_status from the top-level status
    sub_status_map = {
        PaymentStatus.AUTHORIZED: PaymentSubStatus.AUTHORIZED,
        PaymentStatus.CAPTURED: PaymentSubStatus.CAPTURED,
        PaymentStatus.DECLINED: PaymentSubStatus.DECLINED,
        PaymentStatus.ERROR: PaymentSubStatus.ERROR,
        PaymentStatus.PENDING: PaymentSubStatus.CREATED,
        PaymentStatus.CANCELED: PaymentSubStatus.CANCELED,
        PaymentStatus.REFUNDED: PaymentSubStatus.REFUNDED,
    }
    sub_status = sub_status_map.get(target_status, PaymentSubStatus.AUTHORIZED)

    timestamp = now_iso()
    txn_id = str(uuid.uuid4())

    return PaymentRecord(
        id=payment_id,
        status=target_status,
        sub_status=sub_status,
        amount=body.amount,
        currency=body.currency,
        authorization_code=auth_code if target_status == PaymentStatus.AUTHORIZED else None,
        decline_code=decline_code if target_status == PaymentStatus.DECLINED else None,
        created_at=timestamp,
        idempotency_key=body.idempotency_key,
        merchant_reference=body.merchant_reference,
        payment_method=body.payment_method,
        customer=body.customer,
        description=body.description,
        account_id=body.account_id,
        transactions=[
            TransactionRecord(
                id=txn_id,
                type="PURCHASE",
                status=target_status.value,
                amount=body.amount,
                currency=body.currency,
                created_at=timestamp,
            ),
        ],
    )


async def _queue_payment_webhook(
    config: dict[str, Any],
    state: ServerState,
    record: PaymentRecord,
) -> None:
    """Queue a webhook for a payment event if a webhook URL is configured."""
    webhook_url = config.get("webhook_url")
    if not webhook_url:
        return

    event_type = f"payment.{record.status.value.lower()}"
    webhook_payload = WebhookPayload(
        event_type=event_type,
        payment_id=record.id,
        status=record.status.value,
        sub_status=record.sub_status.value,
        amount=record.amount,
        currency=record.currency,
        authorization_code=record.authorization_code,
        timestamp=record.created_at,
        attempt=1,
    )
    await state.webhook_queue.put({
        "payload": webhook_payload.model_dump(),
        "target_url": webhook_url,
        "delay_ms": config.get("webhook_delay_ms", 0),
    })


async def _transition_payment(
    payment_id: str,
    new_status: PaymentStatus,
    new_sub_status: PaymentSubStatus,
    txn_type: str,
    state: ServerState,
) -> PaymentResponse:
    """Validate and apply a state transition to an existing payment.

    Uses a per-payment lock to serialize concurrent transitions on the
    same payment (e.g., concurrent capture and cancel).
    """
    await state.log_request(
        method="POST",
        path=f"/v1/payments/{payment_id}/{txn_type.lower()}",
    )

    # Per-payment lock prevents concurrent capture + cancel from both succeeding
    lock = await state.get_or_create_payment_lock(payment_id)
    async with lock:
        record = await state.get_payment(payment_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"Payment {payment_id} not found")

        config = state.scenario_config
        if config.get("state_transition_validation", True):
            if not record.validate_transition(new_status):
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Invalid state transition: {record.status.value} -> {new_status.value}. "
                        f"Current status {record.status.value} does not allow transition to "
                        f"{new_status.value}."
                    ),
                )

        updated = await state.update_payment_status(payment_id, new_status, new_sub_status)
        if updated is None:
            raise HTTPException(status_code=404, detail=f"Payment {payment_id} not found")

        # Append a transaction record for this operation
        timestamp = now_iso()
        txn_id = str(uuid.uuid4())
        updated.transactions.append(
            TransactionRecord(
                id=txn_id,
                type=txn_type,
                status=new_status.value,
                amount=updated.amount,
                currency=updated.currency,
                created_at=timestamp,
            ),
        )

    # Queue webhook for the state change (outside lock is fine)
    config = state.scenario_config
    webhook_url = config.get("webhook_url")
    if webhook_url:
        event_type = f"payment.{new_status.value.lower()}"
        webhook_payload = WebhookPayload(
            event_type=event_type,
            payment_id=payment_id,
            status=new_status.value,
            sub_status=new_sub_status.value,
            amount=updated.amount,
            currency=updated.currency,
            authorization_code=updated.authorization_code,
            timestamp=timestamp,
            attempt=1,
        )
        await state.webhook_queue.put({
            "payload": webhook_payload.model_dump(),
            "target_url": webhook_url,
            "delay_ms": config.get("webhook_delay_ms", 0),
        })

    return updated.to_response()
