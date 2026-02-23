"""Payment CRUD endpoints.

POST /v1/payments — create a new payment (with scenario-driven behaviour).
GET  /v1/payments/{payment_id} — retrieve a payment by ID.
POST /v1/payments/{payment_id}/refund — refund a payment.
POST /v1/payments/{payment_id}/capture — capture an authorized payment.
POST /v1/payments/{payment_id}/cancel — cancel/void an authorized payment.
"""

from __future__ import annotations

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
from ..behaviors.timeout import apply_timeout_behavior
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

@router.post("/payments", response_model=PaymentResponse, status_code=201)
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

    # 2. Idempotency check (if enabled and key provided)
    if config.get("idempotency_enabled", True) and body.idempotency_key:
        lock = await state.get_or_create_lock(body.idempotency_key)
        async with lock:
            return await _process_payment_under_lock(
                body, body_dict, payment_id, config, state,
            )
    else:
        return await _process_payment(body, body_dict, payment_id, config, state)


async def _process_payment_under_lock(
    body: PaymentRequest,
    body_dict: dict[str, Any],
    payment_id: str,
    config: dict[str, Any],
    state: ServerState,
) -> PaymentResponse:
    """Process a payment while holding the per-idempotency-key lock."""
    assert body.idempotency_key is not None

    try:
        cached = await check_idempotency(body.idempotency_key, body_dict, state)
    except IdempotencyConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    if cached is not None:
        return PaymentResponse(**cached)

    response = await _process_payment(body, body_dict, payment_id, config, state)

    # Store the response for future idempotent replays
    await store_idempotency(
        body.idempotency_key,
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
    """Core payment processing: apply scenario behaviours then create payment."""

    scenario = config.get("scenario", "normal")

    # --- Rate limit check ------------------------------------------------
    try:
        await apply_rate_limit(config, state)
    except RateLimitExceeded as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc

    # --- Timeout scenarios ------------------------------------------------
    if scenario in ("never_reached", "response_lost", "still_processing", "multiple_timeouts"):
        result = await apply_timeout_behavior(config, state, payment_id, body_dict)
        if result is not None and result.get("timeout"):
            # For response_lost the payment already exists in state.
            # We still return a response (the client may have already
            # disconnected), so build one from state if available.
            existing = await state.get_payment(payment_id)
            if existing is not None:
                return existing.to_response()
            # For never_reached / still_processing: nothing was created
            raise HTTPException(
                status_code=504,
                detail="Gateway timeout (simulated)",
            )
        # If result is None (e.g., multiple_timeouts after fail_count),
        # fall through to normal processing.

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
    """Create the payment in the AUTHORIZED state and queue a webhook."""
    success = config.get("success_response", {})
    target_status_str = success.get("status", "AUTHORIZED")
    auth_code = success.get("authorization_code", "AUTH-MOCK-001")

    # Map the string status to enum
    try:
        target_status = PaymentStatus(target_status_str)
    except ValueError:
        target_status = PaymentStatus.AUTHORIZED

    # Determine sub_status from the top-level status
    sub_status_map = {
        PaymentStatus.AUTHORIZED: PaymentSubStatus.AUTHORIZED,
        PaymentStatus.DECLINED: PaymentSubStatus.DECLINED,
        PaymentStatus.ERROR: PaymentSubStatus.ERROR,
        PaymentStatus.PENDING: PaymentSubStatus.CREATED,
        PaymentStatus.CANCELED: PaymentSubStatus.CANCELED,
        PaymentStatus.REFUNDED: PaymentSubStatus.REFUNDED,
    }
    sub_status = sub_status_map.get(target_status, PaymentSubStatus.AUTHORIZED)

    timestamp = now_iso()
    txn_id = str(uuid.uuid4())

    record = PaymentRecord(
        id=payment_id,
        status=target_status,
        sub_status=sub_status,
        amount=body.amount,
        currency=body.currency,
        authorization_code=auth_code if target_status == PaymentStatus.AUTHORIZED else None,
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

    await state.create_payment(record)

    # Queue webhook if a target URL is configured
    webhook_url = config.get("webhook_url")
    if webhook_url:
        event_type = f"payment.{target_status.value.lower()}"
        webhook_payload = WebhookPayload(
            event_type=event_type,
            payment_id=payment_id,
            status=target_status.value,
            sub_status=sub_status.value,
            amount=body.amount,
            currency=body.currency,
            authorization_code=auth_code if target_status == PaymentStatus.AUTHORIZED else None,
            timestamp=timestamp,
            attempt=1,
        )
        await state.webhook_queue.put({
            "payload": webhook_payload.model_dump(),
            "target_url": webhook_url,
            "delay_ms": config.get("webhook_delay_ms", 0),
        })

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
    """Refund a payment. Valid from AUTHORIZED status only."""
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
    """Capture an authorized payment (status stays AUTHORIZED, sub_status -> CAPTURED)."""
    return await _transition_payment(
        payment_id=payment_id,
        # Capture keeps the top-level status as AUTHORIZED but changes sub_status
        new_status=PaymentStatus.AUTHORIZED,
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

async def _transition_payment(
    payment_id: str,
    new_status: PaymentStatus,
    new_sub_status: PaymentSubStatus,
    txn_type: str,
    state: ServerState,
) -> PaymentResponse:
    """Validate and apply a state transition to an existing payment."""
    await state.log_request(
        method="POST",
        path=f"/v1/payments/{payment_id}/{txn_type.lower()}",
    )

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

    # Queue webhook for the state change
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
