"""Background webhook delivery for the mock acquirer."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging

import httpx

from src.contracts.authorization import AuthorizationResponse
from src.contracts.enums import AuthorizationStatus, WebhookEvent
from src.contracts.webhook import WebhookPayload

from .config import AcquirerBehavior

logger = logging.getLogger(__name__)

WEBHOOK_SECRET = "webhook-secret"

# Maps authorization status to the appropriate webhook event type.
_STATUS_TO_EVENT: dict[AuthorizationStatus, WebhookEvent] = {
    AuthorizationStatus.AUTHORIZED: WebhookEvent.AUTHORIZATION_APPROVED,
    AuthorizationStatus.DECLINED: WebhookEvent.AUTHORIZATION_DECLINED,
    AuthorizationStatus.FAILED: WebhookEvent.AUTHORIZATION_FAILED,
}


def _compute_signature(payload_bytes: bytes) -> str:
    """Compute an HMAC-SHA256 signature over the raw payload body."""
    return hmac.new(
        WEBHOOK_SECRET.encode(),
        payload_bytes,
        hashlib.sha256,
    ).hexdigest()


def _build_webhook_payload(
    authorization_response: AuthorizationResponse,
    idempotency_key: str,
    attempt_number: int = 1,
) -> WebhookPayload:
    """Build a ``WebhookPayload`` from an authorization response."""
    event_type = _STATUS_TO_EVENT.get(
        authorization_response.status,
        WebhookEvent.AUTHORIZATION_FAILED,
    )
    payload = WebhookPayload(
        event_type=event_type,
        authorization=authorization_response,
        attempt_number=attempt_number,
        idempotency_key=idempotency_key,
    )
    # Compute and attach the HMAC signature.
    payload_bytes = payload.model_dump_json().encode()
    payload.signature = _compute_signature(payload_bytes)
    return payload


async def dispatch_webhook(
    authorization_response: AuthorizationResponse,
    idempotency_key: str,
    behavior: AcquirerBehavior,
) -> None:
    """Deliver webhook notification(s) according to the current behavior config.

    This is designed to be launched as a ``BackgroundTask`` from a FastAPI
    route so it does **not** block the HTTP response.
    """
    if not behavior.webhook_enabled:
        logger.debug("Webhooks disabled -- skipping delivery.")
        return

    if not behavior.webhook_url:
        logger.debug("No webhook URL configured -- skipping delivery.")
        return

    if behavior.webhook_fail_delivery:
        logger.info("webhook_fail_delivery is set -- simulating delivery failure.")
        return

    # Honour the configured delay before sending.
    if behavior.webhook_delay_ms > 0:
        await asyncio.sleep(behavior.webhook_delay_ms / 1000.0)

    for i in range(behavior.webhook_duplicate_count):
        attempt = i + 1
        payload = _build_webhook_payload(
            authorization_response,
            idempotency_key,
            attempt_number=attempt,
        )
        payload_json = payload.model_dump_json()
        signature = _compute_signature(payload_json.encode())

        headers = {
            "Content-Type": "application/json",
            "X-Webhook-Signature": signature,
            "X-Webhook-Event": payload.event_type.value,
            "X-Webhook-Attempt": str(attempt),
        }

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    behavior.webhook_url,
                    content=payload_json,
                    headers=headers,
                )
                logger.info(
                    "Webhook delivered (attempt %d/%d) -> %s %d",
                    attempt,
                    behavior.webhook_duplicate_count,
                    behavior.webhook_url,
                    resp.status_code,
                )
        except Exception:
            logger.exception(
                "Failed to deliver webhook (attempt %d/%d) to %s",
                attempt,
                behavior.webhook_duplicate_count,
                behavior.webhook_url,
            )
