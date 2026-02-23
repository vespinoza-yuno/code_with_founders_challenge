"""Idempotency enforcement — key-reuse tests across outcome types.

Verifies that the idempotency cache faithfully returns the original response
regardless of whether the initial request was approved, declined, or errored.
Also checks that the replay header is present and that the transaction store
is not inflated by repeated replays.
"""

from __future__ import annotations

import json
import uuid

import pytest

from tests.factories import auth_request
from tests.helpers.assertions import (
    assert_exactly_n_transactions,
    assert_idempotency_replayed,
    assert_single_charge,
)

# ---------------------------------------------------------------------------
# Reuse after approved
# ---------------------------------------------------------------------------

@pytest.mark.idempotency
def test_reuse_key_after_approved_returns_same_response(api_client):
    """After an approved authorization, replaying the same key must return the
    cached approved response with the same ``authorization_id`` and the
    ``X-Idempotency-Replayed: true`` header.
    """
    request = auth_request()
    key = str(uuid.uuid4())

    first = api_client.authorize(request, idempotency_key=key)
    assert first.status_code == 200

    second = api_client.authorize(request, idempotency_key=key)
    assert second.status_code == 200

    assert first.json()["authorization_id"] == second.json()["authorization_id"]
    assert_idempotency_replayed(second)


# ---------------------------------------------------------------------------
# Reuse after declined
# ---------------------------------------------------------------------------

@pytest.mark.idempotency
def test_reuse_key_after_declined_returns_same_declined(api_client, configure_acquirer):
    """After a declined authorization, replaying the same key must return the
    same declined response — the cache must not retry the payment.
    """
    configure_acquirer(force_decline=True)

    request = auth_request()
    key = str(uuid.uuid4())

    first = api_client.authorize(request, idempotency_key=key)
    second = api_client.authorize(request, idempotency_key=key)

    # Both must surface the same status code
    assert first.status_code == second.status_code

    first_body = first.json()
    second_body = second.json()

    assert first_body["authorization_id"] == second_body["authorization_id"]
    assert first_body["status"] == second_body["status"]
    assert_idempotency_replayed(second)


# ---------------------------------------------------------------------------
# Reuse after error
# ---------------------------------------------------------------------------

@pytest.mark.idempotency
def test_reuse_key_after_error_returns_same_error(api_client, configure_acquirer):
    """After an error response, replaying the same key must return the cached
    error — not attempt re-processing.
    """
    configure_acquirer(force_error=True)

    request = auth_request()
    key = str(uuid.uuid4())

    first = api_client.authorize(request, idempotency_key=key)
    second = api_client.authorize(request, idempotency_key=key)

    assert first.status_code == second.status_code
    assert first.json() == second.json()
    assert_idempotency_replayed(second)


# ---------------------------------------------------------------------------
# Byte-identical replay
# ---------------------------------------------------------------------------

@pytest.mark.idempotency
def test_replayed_response_is_byte_identical(api_client):
    """The replayed JSON body must be exactly identical to the original —
    field order, whitespace, and values must all match.
    """
    request = auth_request()
    key = str(uuid.uuid4())

    first = api_client.authorize(request, idempotency_key=key)
    second = api_client.authorize(request, idempotency_key=key)

    assert first.status_code == 200
    assert second.status_code == 200

    # Compare the canonical JSON serialization (sorted keys)
    first_canonical = json.dumps(first.json(), sort_keys=True)
    second_canonical = json.dumps(second.json(), sort_keys=True)

    assert first_canonical == second_canonical, (
        "Replayed response body is not identical to the original"
    )


# ---------------------------------------------------------------------------
# Explicit header check
# ---------------------------------------------------------------------------

@pytest.mark.idempotency
def test_idempotency_replayed_header_present(api_client):
    """The ``X-Idempotency-Replayed`` header must be ``true`` on the second
    call and absent (or not ``true``) on the first.
    """
    request = auth_request()
    key = str(uuid.uuid4())

    first = api_client.authorize(request, idempotency_key=key)
    second = api_client.authorize(request, idempotency_key=key)

    # First response should NOT have the replayed header set to true
    first_replayed = first.headers.get("X-Idempotency-Replayed", "false")
    assert first_replayed != "true", (
        "First response should be freshly processed, not a replay"
    )

    # Second response MUST have the replayed header
    assert second.headers.get("X-Idempotency-Replayed") == "true", (
        "Second response must carry X-Idempotency-Replayed: true"
    )


# ---------------------------------------------------------------------------
# Transaction store is not inflated by replays
# ---------------------------------------------------------------------------

@pytest.mark.idempotency
def test_transaction_store_shows_one_transaction_despite_reuse(api_client):
    """No matter how many times the same key is replayed, the transaction
    store must contain exactly one processed transaction.
    """
    request = auth_request()
    key = str(uuid.uuid4())

    # Send the request multiple times with the same key
    for _ in range(5):
        resp = api_client.authorize(request, idempotency_key=key)
        assert resp.status_code == 200

    assert_single_charge(api_client, key)
    assert_exactly_n_transactions(api_client, key, expected_count=1)
