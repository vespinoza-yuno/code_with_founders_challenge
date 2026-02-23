"""Core authorization endpoint for the mock acquirer."""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
import string
import uuid
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Header, Request, Response
from fastapi.responses import JSONResponse

from src.contracts.authorization import AuthorizationRequest, AuthorizationResponse
from src.contracts.enums import AuthorizationStatus, CardNetwork, DeclineReason

from ..config import AcquirerBehavior
from ..state.idempotency_store import IdempotencyStore
from ..state.transaction_store import TransactionRecord, TransactionStore
from ..webhook_dispatcher import dispatch_webhook

router = APIRouter()

# Timeout duration that exceeds any reasonable client timeout.
# Keep this short enough that pending coroutines do not block server shutdown.
_TIMEOUT_SLEEP_SECONDS = 15


# --------------------------------------------------------------------- #
# Helper utilities
# --------------------------------------------------------------------- #

def _compute_request_hash(body: dict[str, Any]) -> str:
    """SHA-256 hex digest of the canonical JSON representation of *body*."""
    canonical = json.dumps(body, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


def _generate_authorization_code() -> str:
    """6-character random alphanumeric authorization code."""
    return "".join(random.choices(string.ascii_uppercase + string.digits, k=6))


def _detect_card_network(card_number: str) -> CardNetwork:
    """Detect the card network from the card number prefix."""
    if card_number.startswith("4"):
        return CardNetwork.VISA
    if card_number.startswith("5"):
        return CardNetwork.MASTERCARD
    if card_number.startswith("3"):
        return CardNetwork.AMEX
    # Default to Visa for unknown prefixes.
    return CardNetwork.VISA


def _determine_status(
    behavior: AcquirerBehavior,
) -> tuple[AuthorizationStatus, DeclineReason | None, str | None]:
    """Decide the authorization status according to the behavior config.

    Returns a tuple of (status, decline_reason, error_message).
    """
    # Explicit override takes precedence.
    if behavior.force_status is not None:
        status_str = behavior.force_status.lower()
        if status_str == "authorized":
            return AuthorizationStatus.AUTHORIZED, None, None
        if status_str == "declined":
            reason = None
            if behavior.force_decline_reason:
                try:
                    reason = DeclineReason(behavior.force_decline_reason)
                except ValueError:
                    reason = DeclineReason.DO_NOT_HONOR
            else:
                reason = DeclineReason.DO_NOT_HONOR
            return AuthorizationStatus.DECLINED, reason, None
        if status_str == "failed":
            return AuthorizationStatus.FAILED, None, "Forced failure by mock config"
        # Unknown forced status -- treat as failed.
        return AuthorizationStatus.FAILED, None, f"Unknown force_status: {status_str}"

    # Random error rate.
    if behavior.error_rate_percent > 0 and random.random() * 100 < behavior.error_rate_percent:
        return AuthorizationStatus.FAILED, None, "Random error triggered by error_rate_percent"

    # Random decline rate.
    if behavior.decline_rate_percent > 0 and random.random() * 100 < behavior.decline_rate_percent:
        reason = DeclineReason.DO_NOT_HONOR
        if behavior.force_decline_reason:
            try:
                reason = DeclineReason(behavior.force_decline_reason)
            except ValueError:
                pass
        return AuthorizationStatus.DECLINED, reason, None

    # Default: approved.
    return AuthorizationStatus.AUTHORIZED, None, None


# --------------------------------------------------------------------- #
# Route
# --------------------------------------------------------------------- #

@router.post("/v1/authorizations")
async def create_authorization(
    request: Request,
    background_tasks: BackgroundTasks,
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
    retry_attempt: str = Header("0", alias="X-Retry-Attempt"),
) -> Response:
    """Process an authorization request against the mock acquirer."""

    # ----- access shared state from app -----
    behavior: AcquirerBehavior = request.app.state.behavior
    idempotency_store: IdempotencyStore = request.app.state.idempotency_store
    transaction_store: TransactionStore = request.app.state.transaction_store

    # ----- validate Idempotency-Key header -----
    if idempotency_key is None or idempotency_key.strip() == "":
        return JSONResponse(
            status_code=400,
            content={"error": "Idempotency-Key header is required and must not be empty."},
        )
    if len(idempotency_key) > 256:
        return JSONResponse(
            status_code=400,
            content={"error": "Idempotency-Key must not exceed 256 characters."},
        )

    attempt_number = int(retry_attempt)

    # ----- parse & hash the request body -----
    raw_body: bytes = await request.body()
    body_dict: dict[str, Any] = json.loads(raw_body)
    request_hash = _compute_request_hash(body_dict)

    # Validate against the contract model (raises 422 on bad input automatically
    # but we do it explicitly so we can control the flow).
    auth_request = AuthorizationRequest(**body_dict)

    # ----- idempotency check (FIRST) -----
    if behavior.idempotency_mode == "enforce":
        existing = idempotency_store.get(idempotency_key)
        if existing is not None:
            if existing.request_hash != request_hash:
                return JSONResponse(
                    status_code=422,
                    content={
                        "error": (
                            "Idempotency key already used with a different request body."
                        ),
                    },
                )
            # Replay the cached response.
            existing.access_count += 1
            return JSONResponse(
                status_code=200,
                content=existing.response,
                headers={"X-Idempotency-Replayed": "true"},
            )
    # mode == "ignore" or "return_different": skip idempotency check.

    # ----- force_http_status shortcut -----
    if behavior.force_http_status is not None:
        return JSONResponse(
            status_code=behavior.force_http_status,
            content={"error": f"Forced HTTP {behavior.force_http_status} by mock config."},
        )

    # ----- timeout scenarios -----
    if behavior.timeout_on_all_attempts:
        await asyncio.sleep(_TIMEOUT_SLEEP_SECONDS)
        return JSONResponse(status_code=504, content={"error": "Gateway Timeout"})

    if behavior.timeout_on_first_attempt and attempt_number == 0:
        await asyncio.sleep(_TIMEOUT_SLEEP_SECONDS)
        return JSONResponse(status_code=504, content={"error": "Gateway Timeout"})

    # ----- process the authorization -----
    authorization_id = str(uuid.uuid4())
    authorization_code = _generate_authorization_code()
    card_last_four = auth_request.card.number[-4:]
    card_network = _detect_card_network(auth_request.card.number)

    status, decline_reason, error_message = _determine_status(behavior)

    auth_response = AuthorizationResponse(
        authorization_id=authorization_id,
        status=status,
        authorization_code=authorization_code if status == AuthorizationStatus.AUTHORIZED else None,
        amount=auth_request.amount,
        card_last_four=card_last_four,
        card_network=card_network,
        merchant=auth_request.merchant,
        decline_reason=decline_reason,
        error_message=error_message,
        acquirer_reference=f"ACQ-{authorization_id[:8].upper()}",
        idempotency_key=idempotency_key,
        is_retry=attempt_number > 0,
        attempt_number=attempt_number,
    )

    response_dict = json.loads(auth_response.model_dump_json())

    # Record in transaction ledger.
    transaction_store.record(
        TransactionRecord(
            transaction_id=authorization_id,
            idempotency_key=idempotency_key,
            request_body=body_dict,
            response_body=response_dict,
            status=status.value,
            attempt_number=attempt_number,
            was_actually_processed=True,
        )
    )

    # ----- timeout_after_processing (the bug scenario) -----
    if behavior.timeout_after_processing:
        # Use response_delay_ms if configured, otherwise fall back to default.
        delay_s = (behavior.response_delay_ms / 1000.0) if behavior.response_delay_ms > 0 else _TIMEOUT_SLEEP_SECONDS
        # Still store in idempotency store BEFORE sleeping so a retry can
        # observe the processed-but-timed-out state.
        idempotency_store.check_and_store(idempotency_key, request_hash, response_dict)
        # Dispatch webhook -- the payment WAS processed.
        background_tasks.add_task(
            dispatch_webhook, auth_response, idempotency_key, behavior,
        )
        await asyncio.sleep(delay_s)
        return JSONResponse(status_code=504, content={"error": "Gateway Timeout"})

    # ----- store in idempotency store -----
    idempotency_store.check_and_store(idempotency_key, request_hash, response_dict)

    # ----- dispatch webhook -----
    background_tasks.add_task(
        dispatch_webhook, auth_response, idempotency_key, behavior,
    )

    return JSONResponse(status_code=200, content=response_dict)
