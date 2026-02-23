"""Idempotency enforcement — single-charge guarantee tests.

Verifies that the payment authorization API correctly enforces idempotency
semantics: same key + same body returns cached response, same key + different
body is rejected, missing/invalid keys are rejected, and each unique key
creates exactly one transaction in the ledger.
"""

from __future__ import annotations

import uuid

import pytest

from tests.factories import auth_request
from tests.helpers.assertions import (
    assert_exactly_n_transactions,
    assert_idempotency_not_replayed,
    assert_idempotency_replayed,
    assert_single_charge,
)

# ---------------------------------------------------------------------------
# Same key, same body — cached response
# ---------------------------------------------------------------------------

@pytest.mark.idempotency
def test_same_key_same_request_returns_cached_response(api_client):
    """Sending the same request twice with the same idempotency key must
    return the same authorization_id on both calls.  The second response
    should carry the ``X-Idempotency-Replayed: true`` header.
    """
    request = auth_request()
    key = str(uuid.uuid4())

    first = api_client.authorize(request, idempotency_key=key)
    second = api_client.authorize(request, idempotency_key=key)

    assert first.status_code == 200
    assert second.status_code == 200

    first_body = first.json()
    second_body = second.json()

    assert first_body["authorization_id"] == second_body["authorization_id"]

    assert_idempotency_not_replayed(first)
    assert_idempotency_replayed(second)


# ---------------------------------------------------------------------------
# Same key, different body — conflict
# ---------------------------------------------------------------------------

@pytest.mark.idempotency
def test_same_key_different_body_returns_422(api_client):
    """Re-using an idempotency key with a different request body must be
    rejected with HTTP 422 (Unprocessable Entity).
    """
    key = str(uuid.uuid4())

    original = auth_request(amount_value=10000, currency="USD")
    modified = auth_request(amount_value=99999, currency="USD")

    first = api_client.authorize(original, idempotency_key=key)
    assert first.status_code == 200

    second = api_client.authorize(modified, idempotency_key=key)
    assert second.status_code == 422


# ---------------------------------------------------------------------------
# Different keys, same body — two authorizations
# ---------------------------------------------------------------------------

@pytest.mark.idempotency
def test_different_keys_same_request_creates_two_authorizations(api_client):
    """Two requests with different idempotency keys — even if the body is
    identical — must each produce an independent authorization.
    """
    request = auth_request()
    key_a = str(uuid.uuid4())
    key_b = str(uuid.uuid4())

    resp_a = api_client.authorize(request, idempotency_key=key_a)
    resp_b = api_client.authorize(request, idempotency_key=key_b)

    assert resp_a.status_code == 200
    assert resp_b.status_code == 200

    auth_id_a = resp_a.json()["authorization_id"]
    auth_id_b = resp_b.json()["authorization_id"]

    assert auth_id_a != auth_id_b, (
        "Different idempotency keys must create distinct authorizations"
    )


# ---------------------------------------------------------------------------
# Missing / malformed idempotency key
# ---------------------------------------------------------------------------

@pytest.mark.idempotency
def test_missing_idempotency_key_returns_400(api_client):
    """A request with no ``Idempotency-Key`` header at all must be rejected
    with HTTP 400.
    """
    request = auth_request()
    resp = api_client.authorize_raw(
        json_body=request.model_dump(),
        idempotency_key=None,
    )
    assert resp.status_code == 400


@pytest.mark.idempotency
def test_empty_idempotency_key_returns_400(api_client):
    """An empty-string idempotency key must be rejected with HTTP 400."""
    request = auth_request()
    resp = api_client.authorize_raw(
        json_body=request.model_dump(),
        idempotency_key="",
    )
    assert resp.status_code == 400


@pytest.mark.idempotency
def test_overlength_idempotency_key_returns_400(api_client):
    """An idempotency key exceeding 256 characters must be rejected with
    HTTP 400.
    """
    request = auth_request()
    long_key = "k" * 257
    resp = api_client.authorize_raw(
        json_body=request.model_dump(),
        idempotency_key=long_key,
    )
    assert resp.status_code == 400


# ---------------------------------------------------------------------------
# Ledger verification
# ---------------------------------------------------------------------------

@pytest.mark.idempotency
def test_single_request_creates_exactly_one_transaction(api_client):
    """A single authorization request must produce exactly one transaction
    entry in the internal ledger.
    """
    request = auth_request()
    key = str(uuid.uuid4())

    resp = api_client.authorize(request, idempotency_key=key)
    assert resp.status_code == 200

    assert_single_charge(api_client, key)
    assert_exactly_n_transactions(api_client, key, expected_count=1)
