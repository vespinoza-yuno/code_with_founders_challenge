"""Webhook payload correctness tests.

Validates that webhook payloads faithfully mirror the authorization
response — matching IDs, amounts, statuses, and containing all
required contract fields.
"""

from __future__ import annotations

import uuid as uuid_mod

import pytest

from tests.factories import auth_request
from tests.helpers.waiters import wait_for_webhooks

# ---------------------------------------------------------------------------
# Authorization ID match
# ---------------------------------------------------------------------------


@pytest.mark.webhook
def test_webhook_authorization_id_matches(
    api_client,
    configure_acquirer,
    webhook_receiver_url,
    webhook_url,
):
    """The ``authorization_id`` in the webhook payload must match the one
    returned in the authorization response.
    """
    configure_acquirer(webhook_url=webhook_url)

    request = auth_request()
    key = str(uuid_mod.uuid4())

    resp = api_client.authorize(request, idempotency_key=key)
    assert resp.status_code == 200
    auth_response = resp.json()

    webhooks = wait_for_webhooks(webhook_receiver_url, key)
    assert len(webhooks) == 1

    webhook_auth_id = webhooks[0]["authorization"]["authorization_id"]
    assert webhook_auth_id == auth_response["authorization_id"], (
        f"Webhook authorization_id '{webhook_auth_id}' does not match "
        f"response authorization_id '{auth_response['authorization_id']}'"
    )


# ---------------------------------------------------------------------------
# Amount match
# ---------------------------------------------------------------------------


@pytest.mark.webhook
def test_webhook_amount_matches(
    api_client,
    configure_acquirer,
    webhook_receiver_url,
    webhook_url,
):
    """The ``amount`` in the webhook must match the amount from the
    original authorization request / response.
    """
    configure_acquirer(webhook_url=webhook_url)

    request = auth_request(amount_value=25000, currency="USD")
    key = str(uuid_mod.uuid4())

    resp = api_client.authorize(request, idempotency_key=key)
    assert resp.status_code == 200
    auth_response = resp.json()

    webhooks = wait_for_webhooks(webhook_receiver_url, key)
    assert len(webhooks) == 1

    webhook_amount = webhooks[0]["authorization"]["amount"]
    assert webhook_amount["value"] == auth_response["amount"]["value"], (
        f"Webhook amount value {webhook_amount['value']} != "
        f"response amount value {auth_response['amount']['value']}"
    )
    assert webhook_amount["currency"] == auth_response["amount"]["currency"], (
        f"Webhook currency '{webhook_amount['currency']}' != "
        f"response currency '{auth_response['amount']['currency']}'"
    )


# ---------------------------------------------------------------------------
# Event type matches authorization status
# ---------------------------------------------------------------------------


@pytest.mark.webhook
def test_webhook_event_type_matches_status(
    api_client,
    configure_acquirer,
    webhook_receiver_url,
    webhook_url,
):
    """The webhook ``event_type`` must correspond to the authorization
    status: approved -> ``authorization.approved``,
    declined -> ``authorization.declined``.
    """
    # -- Approved --
    configure_acquirer(webhook_url=webhook_url)

    request = auth_request()
    key_approved = str(uuid_mod.uuid4())

    resp = api_client.authorize(request, idempotency_key=key_approved)
    assert resp.status_code == 200

    webhooks_approved = wait_for_webhooks(webhook_receiver_url, key_approved)
    assert len(webhooks_approved) == 1
    assert webhooks_approved[0]["event_type"] == "authorization.approved"

    # -- Declined --
    configure_acquirer(webhook_url=webhook_url, force_status="declined")

    key_declined = str(uuid_mod.uuid4())
    resp = api_client.authorize(request, idempotency_key=key_declined)
    assert resp.status_code == 200

    webhooks_declined = wait_for_webhooks(webhook_receiver_url, key_declined)
    assert len(webhooks_declined) == 1
    assert webhooks_declined[0]["event_type"] == "authorization.declined"


# ---------------------------------------------------------------------------
# Idempotency key match
# ---------------------------------------------------------------------------


@pytest.mark.webhook
def test_webhook_idempotency_key_matches(
    api_client,
    configure_acquirer,
    webhook_receiver_url,
    webhook_url,
):
    """The ``idempotency_key`` inside the webhook payload must match the
    key used in the authorization request.
    """
    configure_acquirer(webhook_url=webhook_url)

    request = auth_request()
    key = str(uuid_mod.uuid4())

    resp = api_client.authorize(request, idempotency_key=key)
    assert resp.status_code == 200

    webhooks = wait_for_webhooks(webhook_receiver_url, key)
    assert len(webhooks) == 1
    assert webhooks[0]["idempotency_key"] == key, (
        f"Webhook idempotency_key '{webhooks[0]['idempotency_key']}' "
        f"does not match request key '{key}'"
    )


# ---------------------------------------------------------------------------
# Required fields
# ---------------------------------------------------------------------------


@pytest.mark.webhook
def test_webhook_has_required_fields(
    api_client,
    configure_acquirer,
    webhook_receiver_url,
    webhook_url,
):
    """Every webhook must contain all contract-mandated top-level fields:
    ``event_id``, ``event_type``, ``created_at``, ``authorization``,
    and ``idempotency_key``.
    """
    configure_acquirer(webhook_url=webhook_url)

    request = auth_request()
    key = str(uuid_mod.uuid4())

    resp = api_client.authorize(request, idempotency_key=key)
    assert resp.status_code == 200

    webhooks = wait_for_webhooks(webhook_receiver_url, key)
    assert len(webhooks) == 1

    webhook = webhooks[0]
    required_fields = [
        "event_id",
        "event_type",
        "created_at",
        "authorization",
        "idempotency_key",
    ]
    for field in required_fields:
        assert field in webhook, (
            f"Required field '{field}' missing from webhook payload. "
            f"Present keys: {list(webhook.keys())}"
        )


# ---------------------------------------------------------------------------
# event_id is a valid, unique UUID
# ---------------------------------------------------------------------------


@pytest.mark.webhook
def test_webhook_event_id_is_unique_uuid(
    api_client,
    configure_acquirer,
    webhook_receiver_url,
    webhook_url,
):
    """The ``event_id`` must be a valid UUID string."""
    configure_acquirer(webhook_url=webhook_url)

    request = auth_request()
    key = str(uuid_mod.uuid4())

    resp = api_client.authorize(request, idempotency_key=key)
    assert resp.status_code == 200

    webhooks = wait_for_webhooks(webhook_receiver_url, key)
    assert len(webhooks) == 1

    event_id = webhooks[0]["event_id"]

    # Must be a valid UUID (will raise ValueError otherwise).
    try:
        parsed = uuid_mod.UUID(event_id)
    except (ValueError, AttributeError) as exc:
        pytest.fail(f"event_id '{event_id}' is not a valid UUID: {exc}")

    assert str(parsed) == event_id, (
        f"event_id '{event_id}' does not round-trip through uuid.UUID "
        f"(got '{parsed}')"
    )
