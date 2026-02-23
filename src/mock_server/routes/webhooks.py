"""Webhook delivery background task and introspection endpoint.

A long-running asyncio task reads from the state's webhook_queue, waits
for the configured delay, and delivers payloads to the target URL via
httpx.  Failed deliveries are retried up to 3 times with exponential
backoff (1s, 2s, 4s).
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

import httpx
from fastapi import APIRouter, Depends

from ..models.webhook import WebhookDelivery, WebhookPayload
from ..state import ServerState, get_state

logger = logging.getLogger("mock_server.webhooks")

router = APIRouter(prefix="/v1/mock", tags=["webhooks"])

# Module-level handle to the background task so it can be cancelled on shutdown
_delivery_task: asyncio.Task[None] | None = None


# ------------------------------------------------------------------
# Background delivery loop
# ------------------------------------------------------------------

async def start_webhook_delivery(state: ServerState) -> None:
    """Start the background webhook delivery task."""
    global _delivery_task  # noqa: PLW0603
    if _delivery_task is not None and not _delivery_task.done():
        return
    _delivery_task = asyncio.create_task(_delivery_loop(state))


async def stop_webhook_delivery() -> None:
    """Cancel the background task gracefully."""
    global _delivery_task  # noqa: PLW0603
    if _delivery_task is not None and not _delivery_task.done():
        _delivery_task.cancel()
        try:
            await _delivery_task
        except asyncio.CancelledError:
            pass
    _delivery_task = None


async def _delivery_loop(state: ServerState) -> None:
    """Continuously drain the webhook queue and deliver payloads."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        while True:
            try:
                item: dict[str, Any] = await state.webhook_queue.get()
            except asyncio.CancelledError:
                break

            try:
                await _deliver_webhook(item, state, client)
            except Exception:
                logger.exception("Unhandled error in webhook delivery")
            finally:
                state.webhook_queue.task_done()


async def _deliver_webhook(
    item: dict[str, Any],
    state: ServerState,
    client: httpx.AsyncClient,
) -> None:
    """Deliver a single webhook with retry logic."""
    payload = item["payload"]
    target_url = item["target_url"]
    delay_ms = item.get("delay_ms", 0)
    max_attempts = 3
    delivery_id = str(uuid.uuid4())

    delivery = WebhookDelivery(
        id=delivery_id,
        payload=WebhookPayload(**payload),
        target_url=target_url,
        delivered=False,
        attempts=0,
        max_attempts=max_attempts,
    )

    # Wait for configured delay before first attempt
    if delay_ms > 0:
        await asyncio.sleep(delay_ms / 1000.0)

    last_error: str | None = None

    for attempt in range(1, max_attempts + 1):
        delivery.attempts = attempt
        # Update the attempt number inside the payload
        payload["attempt"] = attempt

        try:
            response = await client.post(target_url, json=payload)
            if 200 <= response.status_code < 300:
                delivery.delivered = True
                delivery.last_error = None
                logger.info(
                    "Webhook %s delivered to %s (attempt %d, status %d)",
                    delivery_id,
                    target_url,
                    attempt,
                    response.status_code,
                )
                break
            else:
                last_error = (
                    f"Non-2xx response: {response.status_code} {response.text[:200]}"
                )
                delivery.last_error = last_error
                logger.warning(
                    "Webhook %s delivery attempt %d failed: %s",
                    delivery_id,
                    attempt,
                    last_error,
                )
        except httpx.HTTPError as exc:
            last_error = f"HTTP error: {exc}"
            delivery.last_error = last_error
            logger.warning(
                "Webhook %s delivery attempt %d error: %s",
                delivery_id,
                attempt,
                last_error,
            )

        # Exponential backoff: 1s, 2s, 4s
        if attempt < max_attempts:
            backoff = 2 ** (attempt - 1)
            await asyncio.sleep(backoff)

    # Store the delivery record for introspection
    state.webhook_deliveries.append({
        "id": delivery_id,
        "payload": payload,
        "target_url": target_url,
        "delivered": delivery.delivered,
        "attempts": delivery.attempts,
        "max_attempts": max_attempts,
        "last_error": last_error if not delivery.delivered else None,
    })


# ------------------------------------------------------------------
# Introspection endpoint
# ------------------------------------------------------------------

@router.get("/webhooks")
async def list_webhooks(
    state: ServerState = Depends(get_state),
) -> list[dict[str, Any]]:
    """Return all webhook delivery records."""
    return list(state.webhook_deliveries)
