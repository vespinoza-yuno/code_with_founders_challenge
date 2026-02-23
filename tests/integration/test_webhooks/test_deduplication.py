"""Webhook deduplication and idempotency tests.

Verifies that the system correctly deduplicates webhook deliveries:
replaying an authorization with the same idempotency key must not
trigger additional webhooks, duplicate webhooks carry distinct
event IDs, and concurrent same-key requests produce only one webhook.
"""

from __future__ import annotations

import asyncio
import time
import uuid

import pytest

from tests.factories import auth_request
from tests.helpers.concurrency import fire_concurrent_authorizations
from tests.helpers.waiters import wait_for_webhooks

# ---------------------------------------------------------------------------
# Idempotent replay — no extra webhook
# ---------------------------------------------------------------------------


@pytest.mark.webhook
def test_idempotent_replay_no_extra_webhook(
    api_client,
    configure_acquirer,
    webhook_receiver_url,
    webhook_url,
):
    """Sending the same authorization request twice with the same
    idempotency key must produce only one webhook — the replayed
    (cached) response should NOT trigger another delivery.
    """
    configure_acquirer(webhook_url=webhook_url)

    request = auth_request()
    key = str(uuid.uuid4())

    # First request — produces the authorization and webhook.
    first = api_client.authorize(request, idempotency_key=key)
    assert first.status_code == 200

    # Wait for the first webhook to arrive.
    webhooks = wait_for_webhooks(webhook_receiver_url, key, timeout=5.0)
    assert len(webhooks) == 1, (
        f"Expected 1 webhook after first request, got {len(webhooks)}"
    )

    # Replay the same request (idempotency cache hit).
    second = api_client.authorize(request, idempotency_key=key)
    assert second.status_code == 200

    # Give ample time for a spurious duplicate to arrive.
    time.sleep(2.0)

    webhooks_after = wait_for_webhooks(webhook_receiver_url, key, timeout=1.0)
    assert len(webhooks_after) == 1, (
        f"Expected exactly 1 webhook after idempotent replay, "
        f"got {len(webhooks_after)}"
    )


# ---------------------------------------------------------------------------
# Duplicate webhooks — unique event_ids
# ---------------------------------------------------------------------------


@pytest.mark.webhook
def test_duplicate_webhooks_have_unique_event_ids(
    api_client,
    configure_acquirer,
    webhook_receiver_url,
    webhook_url,
):
    """When ``webhook_duplicate_count=2`` the acquirer sends two copies.
    Each copy must carry a distinct ``event_id``.
    """
    configure_acquirer(webhook_url=webhook_url, webhook_duplicate_count=2)

    request = auth_request()
    key = str(uuid.uuid4())

    resp = api_client.authorize(request, idempotency_key=key)
    assert resp.status_code == 200

    webhooks = wait_for_webhooks(
        webhook_receiver_url, key, timeout=5.0, expected_count=2,
    )
    assert len(webhooks) == 2, (
        f"Expected 2 duplicate webhooks, received {len(webhooks)}"
    )

    event_ids = [wh["event_id"] for wh in webhooks]
    assert len(set(event_ids)) == 2, (
        f"Duplicate webhooks must have unique event_ids, "
        f"got: {event_ids}"
    )


# ---------------------------------------------------------------------------
# Race condition — concurrent same-key requests yield one webhook
# ---------------------------------------------------------------------------


@pytest.mark.webhook
@pytest.mark.race_condition
def test_race_condition_only_one_webhook(
    configure_acquirer,
    mock_acquirer_url,
    webhook_receiver_url,
    webhook_url,
):
    """When 3 concurrent requests share the same idempotency key, exactly
    one webhook must be delivered — the idempotency layer must prevent
    the other two from generating additional webhooks.
    """
    configure_acquirer(webhook_url=webhook_url)

    request = auth_request()
    key = str(uuid.uuid4())

    # Fire 3 concurrent authorizations with the same key.
    results = asyncio.run(
        fire_concurrent_authorizations(
            base_url=mock_acquirer_url,
            request=request,
            idempotency_key=key,
            count=3,
            timeout=10.0,
        )
    )

    # At least one must have succeeded.
    success_count = sum(1 for r in results if r["status_code"] == 200)
    assert success_count >= 1, (
        f"Expected at least 1 successful response, got {success_count}. "
        f"Results: {results}"
    )

    # Allow enough time for any spurious webhooks to arrive.
    time.sleep(3.0)

    webhooks = wait_for_webhooks(webhook_receiver_url, key, timeout=2.0)
    assert len(webhooks) == 1, (
        f"Expected exactly 1 webhook for concurrent same-key requests, "
        f"but received {len(webhooks)}"
    )
