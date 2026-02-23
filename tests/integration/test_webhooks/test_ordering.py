"""Webhook ordering tests.

Verifies that webhooks arrive in a sensible chronological order and
that their ``created_at`` timestamps are consistent with the timing
of the originating authorization requests.
"""

from __future__ import annotations

import uuid
from datetime import datetime

import pytest

from tests.factories import auth_request
from tests.helpers.waiters import wait_for_webhooks

# ---------------------------------------------------------------------------
# Multiple authorizations — webhooks arrive in chronological order
# ---------------------------------------------------------------------------


@pytest.mark.webhook
def test_multiple_authorizations_webhooks_arrive_in_order(
    api_client,
    configure_acquirer,
    webhook_receiver_url,
    webhook_url,
):
    """When three authorizations are sent sequentially with unique keys,
    their corresponding webhooks must have ``created_at`` timestamps in
    ascending (non-decreasing) order.
    """
    configure_acquirer(webhook_url=webhook_url)

    request = auth_request()
    keys = [str(uuid.uuid4()) for _ in range(3)]

    # Send three authorizations one after another.
    for key in keys:
        resp = api_client.authorize(request, idempotency_key=key)
        assert resp.status_code == 200

    # Collect all three webhooks.
    all_webhooks = []
    for key in keys:
        webhooks = wait_for_webhooks(webhook_receiver_url, key, timeout=5.0)
        assert len(webhooks) >= 1, (
            f"No webhook received for key '{key}'"
        )
        all_webhooks.append(webhooks[0])

    # Verify ascending created_at order.
    timestamps = [
        datetime.fromisoformat(wh["created_at"])
        for wh in all_webhooks
    ]

    for i in range(len(timestamps) - 1):
        assert timestamps[i] <= timestamps[i + 1], (
            f"Webhook ordering violated: webhook[{i}].created_at "
            f"({timestamps[i].isoformat()}) > webhook[{i + 1}].created_at "
            f"({timestamps[i + 1].isoformat()})"
        )


# ---------------------------------------------------------------------------
# Webhook created_at must not precede the authorization created_at
# ---------------------------------------------------------------------------


@pytest.mark.webhook
def test_webhook_created_at_after_authorization(
    api_client,
    configure_acquirer,
    webhook_receiver_url,
    webhook_url,
):
    """The webhook ``created_at`` timestamp must be greater than or equal
    to the authorization ``created_at`` — i.e., the webhook cannot have
    been "created" before the authorization it describes.
    """
    configure_acquirer(webhook_url=webhook_url)

    request = auth_request()
    key = str(uuid.uuid4())

    resp = api_client.authorize(request, idempotency_key=key)
    assert resp.status_code == 200
    auth_response = resp.json()

    webhooks = wait_for_webhooks(webhook_receiver_url, key)
    assert len(webhooks) >= 1

    auth_created = datetime.fromisoformat(auth_response["created_at"])
    webhook_created = datetime.fromisoformat(webhooks[0]["created_at"])

    assert webhook_created >= auth_created, (
        f"Webhook created_at ({webhook_created.isoformat()}) is earlier than "
        f"authorization created_at ({auth_created.isoformat()})"
    )
