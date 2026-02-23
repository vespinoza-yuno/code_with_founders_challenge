"""Webhook delivery correctness tests.

Verifies that the mock acquirer reliably delivers webhook notifications
after processing authorization requests — including approved, declined,
and failed outcomes — and honours the ``webhook_enabled`` toggle.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from tests.factories import auth_request
from tests.helpers.waiters import wait_for_webhooks

# ---------------------------------------------------------------------------
# Happy path — approved authorization delivers exactly one webhook
# ---------------------------------------------------------------------------


@pytest.mark.webhook
def test_approved_authorization_sends_one_webhook(
    api_client,
    configure_acquirer,
    webhook_receiver_url,
    webhook_url,
):
    """An approved authorization must trigger exactly one webhook delivery."""
    configure_acquirer(webhook_url=webhook_url)

    request = auth_request()
    key = str(uuid.uuid4())

    resp = api_client.authorize(request, idempotency_key=key)
    assert resp.status_code == 200

    webhooks = wait_for_webhooks(webhook_receiver_url, key)

    assert len(webhooks) == 1, (
        f"Expected exactly 1 webhook for key '{key}', received {len(webhooks)}"
    )
    assert webhooks[0]["event_type"] == "authorization.approved"


# ---------------------------------------------------------------------------
# Declined authorization
# ---------------------------------------------------------------------------


@pytest.mark.webhook
def test_declined_authorization_sends_webhook(
    api_client,
    configure_acquirer,
    webhook_receiver_url,
    webhook_url,
):
    """A declined authorization must deliver a webhook with event_type
    ``authorization.declined``.
    """
    configure_acquirer(webhook_url=webhook_url, force_status="declined")

    request = auth_request()
    key = str(uuid.uuid4())

    resp = api_client.authorize(request, idempotency_key=key)
    assert resp.status_code == 200

    webhooks = wait_for_webhooks(webhook_receiver_url, key)

    assert len(webhooks) == 1
    assert webhooks[0]["event_type"] == "authorization.declined"


# ---------------------------------------------------------------------------
# Failed authorization
# ---------------------------------------------------------------------------


@pytest.mark.webhook
def test_failed_authorization_sends_webhook(
    api_client,
    configure_acquirer,
    webhook_receiver_url,
    webhook_url,
):
    """A failed authorization must deliver a webhook with event_type
    ``authorization.failed``.
    """
    configure_acquirer(webhook_url=webhook_url, force_status="failed")

    request = auth_request()
    key = str(uuid.uuid4())

    resp = api_client.authorize(request, idempotency_key=key)
    assert resp.status_code == 200

    webhooks = wait_for_webhooks(webhook_receiver_url, key)

    assert len(webhooks) == 1
    assert webhooks[0]["event_type"] == "authorization.failed"


# ---------------------------------------------------------------------------
# Webhooks disabled — nothing should arrive
# ---------------------------------------------------------------------------


@pytest.mark.webhook
def test_webhook_disabled_sends_nothing(
    api_client,
    configure_acquirer,
    webhook_receiver_url,
    webhook_url,
):
    """When ``webhook_enabled=False`` no webhook must be delivered,
    even after a generous polling timeout.
    """
    configure_acquirer(webhook_url=webhook_url, webhook_enabled=False)

    request = auth_request()
    key = str(uuid.uuid4())

    resp = api_client.authorize(request, idempotency_key=key)
    assert resp.status_code == 200

    # Wait long enough to be confident nothing is coming.
    webhooks = wait_for_webhooks(webhook_receiver_url, key, timeout=2.0)

    assert len(webhooks) == 0, (
        f"Expected 0 webhooks when disabled, but received {len(webhooks)}"
    )


# ---------------------------------------------------------------------------
# SLA — webhook must arrive within 5 seconds
# ---------------------------------------------------------------------------


@pytest.mark.webhook
def test_webhook_delivered_within_sla(
    api_client,
    configure_acquirer,
    webhook_receiver_url,
    webhook_url,
):
    """The webhook must be received within the 5-second SLA window after
    the authorization is processed.
    """
    configure_acquirer(webhook_url=webhook_url)

    request = auth_request()
    key = str(uuid.uuid4())

    before = datetime.now(UTC)
    resp = api_client.authorize(request, idempotency_key=key)
    assert resp.status_code == 200

    webhooks = wait_for_webhooks(webhook_receiver_url, key, timeout=5.0)
    assert len(webhooks) >= 1, "Webhook was not delivered within the 5s SLA"

    received_at = datetime.fromisoformat(webhooks[0]["received_at"])
    elapsed = (received_at - before).total_seconds()

    assert elapsed <= 5.0, (
        f"Webhook arrived {elapsed:.2f}s after authorization — exceeds 5s SLA"
    )


# ---------------------------------------------------------------------------
# Signature — webhook must contain a non-empty signature field
# ---------------------------------------------------------------------------


@pytest.mark.webhook
def test_webhook_has_signature_header(
    api_client,
    configure_acquirer,
    webhook_receiver_url,
    webhook_url,
):
    """Every delivered webhook must include a non-empty ``signature`` field
    (HMAC-SHA256 hex digest).
    """
    configure_acquirer(webhook_url=webhook_url)

    request = auth_request()
    key = str(uuid.uuid4())

    resp = api_client.authorize(request, idempotency_key=key)
    assert resp.status_code == 200

    webhooks = wait_for_webhooks(webhook_receiver_url, key)
    assert len(webhooks) == 1

    signature = webhooks[0].get("signature")
    assert signature, "Webhook 'signature' field is missing or empty"
    assert isinstance(signature, str)
    assert len(signature) > 0
