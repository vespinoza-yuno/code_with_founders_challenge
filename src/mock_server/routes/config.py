"""Test configuration and introspection endpoints.

These endpoints allow test code to:
- Configure the mock server's behaviour before each test scenario.
- Reset all state between tests.
- Inspect the request log for assertion purposes.
- Force payment status transitions for testing.
- Receive webhooks via an internal sink.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..models.payment import PaymentStatus, PaymentSubStatus, now_iso
from ..state import ServerState, get_state

router = APIRouter(prefix="/v1/mock", tags=["config"])


# ------------------------------------------------------------------
# Request / response schemas
# ------------------------------------------------------------------

class ScenarioConfig(BaseModel):
    """Payload accepted by POST /v1/mock/configure."""

    scenario: str = Field(
        default="normal",
        description=(
            "Scenario name: 'normal', 'response_lost', 'never_reached', "
            "'still_processing', 'multiple_timeouts', 'intermittent', 'rate_limit'"
        ),
    )
    delay_ms: int = Field(
        default=0,
        description="Delay in milliseconds for timeout scenarios",
    )
    fail_count: int = Field(
        default=0,
        description="Number of requests that should fail before succeeding",
    )
    success_response: dict[str, Any] = Field(
        default_factory=lambda: {
            "status": "AUTHORIZED",
            "authorization_code": "AUTH-MOCK-001",
        },
        description="Response fields for successful payments",
    )
    idempotency_enabled: bool = Field(
        default=True,
        description="Whether idempotency checking is active",
    )
    webhook_url: str | None = Field(
        default=None,
        description="URL to deliver webhooks to (None = no webhooks)",
    )
    webhook_delay_ms: int = Field(
        default=0,
        description="Artificial delay before webhook delivery",
    )
    rate_limit_threshold: int = Field(
        default=100,
        description="Number of allowed requests before 429 is returned",
    )
    state_transition_validation: bool = Field(
        default=True,
        description="Whether to enforce valid payment state transitions",
    )
    force_status: str | None = Field(
        default=None,
        description="Force all payments to this status (e.g., 'DECLINED', 'PENDING')",
    )
    decline_code: str | None = Field(
        default=None,
        description="Decline reason code when force_status is DECLINED",
    )
    idempotency_ttl_seconds: int | None = Field(
        default=None,
        description="TTL for idempotency keys in seconds (None = no expiry)",
    )
    webhook_sink_fail_count: int = Field(
        default=0,
        description="Number of times the webhook sink should return 500 before succeeding",
    )


class RequestCountResponse(BaseModel):
    """Response for GET /v1/mock/requests/count."""

    count: int
    by_path: dict[str, int] = Field(default_factory=dict)


class SetStatusRequest(BaseModel):
    """Payload for POST /v1/mock/payments/{id}/set-status."""

    status: str
    decline_code: str | None = None
    check_transition: bool = Field(
        default=False,
        description="If true, enforce state transition validation before applying",
    )


# ------------------------------------------------------------------
# Endpoints
# ------------------------------------------------------------------

@router.post("/configure")
async def configure_scenario(
    body: ScenarioConfig,
    state: ServerState = Depends(get_state),
) -> dict[str, Any]:
    """Merge behaviour configuration for subsequent payment requests.

    Only fields explicitly set in the request body are updated;
    unset fields retain their current values.
    """
    update = body.model_dump(exclude_unset=True)
    state.scenario_config.update(update)
    # Reset counters when scenario changes so fail_count tracking starts fresh.
    if "scenario" in update or "fail_count" in update:
        state.request_counters = {}
    return {"status": "configured", "config": state.scenario_config}


@router.post("/reset")
async def reset_state(
    state: ServerState = Depends(get_state),
) -> dict[str, str]:
    """Clear all payments, idempotency cache, request log, and counters."""
    await state.reset()
    return {"status": "reset"}


@router.get("/requests")
async def get_requests(
    state: ServerState = Depends(get_state),
) -> list[dict[str, Any]]:
    """Return the full ordered request log."""
    return list(state.request_log)


@router.get("/requests/count")
async def get_request_count(
    path: str | None = None,
    state: ServerState = Depends(get_state),
) -> RequestCountResponse:
    """Return request counts, optionally filtered by path."""
    total = await state.get_request_count(path)

    # Build per-path breakdown
    by_path: dict[str, int] = {}
    for entry in state.request_log:
        p = entry.get("path", "unknown")
        by_path[p] = by_path.get(p, 0) + 1

    if path is not None:
        by_path = {path: by_path.get(path, 0)}

    return RequestCountResponse(count=total, by_path=by_path)


# ------------------------------------------------------------------
# Admin: Force payment status (for state-transition BDD tests)
# ------------------------------------------------------------------

@router.post("/payments/{payment_id}/set-status")
async def set_payment_status(
    payment_id: str,
    body: SetStatusRequest,
    state: ServerState = Depends(get_state),
) -> dict[str, Any]:
    """Force a payment to a specific status (test-only admin endpoint)."""
    record = await state.get_payment(payment_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"Payment {payment_id} not found")

    try:
        new_status = PaymentStatus(body.status)
    except ValueError:
        raise HTTPException(
            status_code=400, detail=f"Invalid status: {body.status}"
        )

    # Optionally enforce state transition validation
    if body.check_transition:
        if not record.validate_transition(new_status):
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Invalid state transition: {record.status.value} -> {new_status.value}. "
                    f"Current status {record.status.value} does not allow transition to "
                    f"{new_status.value}."
                ),
            )

    sub_status_map = {
        PaymentStatus.AUTHORIZED: PaymentSubStatus.AUTHORIZED,
        PaymentStatus.CAPTURED: PaymentSubStatus.CAPTURED,
        PaymentStatus.DECLINED: PaymentSubStatus.DECLINED,
        PaymentStatus.ERROR: PaymentSubStatus.ERROR,
        PaymentStatus.PENDING: PaymentSubStatus.CREATED,
        PaymentStatus.CANCELED: PaymentSubStatus.CANCELED,
        PaymentStatus.REFUNDED: PaymentSubStatus.REFUNDED,
    }
    new_sub = sub_status_map.get(new_status, PaymentSubStatus.AUTHORIZED)

    record.status = new_status
    record.sub_status = new_sub
    record.updated_at = now_iso()
    if body.decline_code:
        record.decline_code = body.decline_code

    return {"status": "updated", "payment_id": payment_id, "new_status": body.status}


# ------------------------------------------------------------------
# Webhook sink (receives webhooks from the delivery loop)
# ------------------------------------------------------------------

@router.post("/webhook-sink")
async def webhook_sink(
    request: Request,
    state: ServerState = Depends(get_state),
) -> dict[str, str]:
    """Internal webhook sink for testing webhook delivery.

    Supports configurable failure: returns 500 for the first
    ``webhook_sink_fail_count`` requests, then 200.
    """
    fail_count = state.scenario_config.get("webhook_sink_fail_count", 0)
    counter = state.increment_counter("webhook_sink")

    if counter <= fail_count:
        raise HTTPException(status_code=500, detail="Simulated webhook delivery failure")

    return {"status": "received"}
