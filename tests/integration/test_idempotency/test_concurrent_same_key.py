"""Idempotency enforcement — concurrent same-key race-condition tests.

Verifies that even under concurrent access the payment API never creates
more than one processed transaction for a given idempotency key.  These
tests exercise the locking / serialization layer that prevents double
charges during parallel retries.
"""

from __future__ import annotations

import uuid

import pytest

from tests.factories import auth_request
from tests.helpers.assertions import (
    assert_no_double_charge,
    assert_single_charge,
)
from tests.helpers.concurrency import fire_concurrent_authorizations

# ---------------------------------------------------------------------------
# Two concurrent requests — exactly one charge
# ---------------------------------------------------------------------------

@pytest.mark.idempotency
@pytest.mark.race_condition
@pytest.mark.asyncio
async def test_two_concurrent_requests_same_key_one_charge(
    mock_acquirer_url,
    api_client,
):
    """Fire 2 concurrent authorization requests with the same idempotency
    key.  Exactly one processed transaction must exist in the ledger.
    """
    request = auth_request()
    key = str(uuid.uuid4())

    results = await fire_concurrent_authorizations(
        mock_acquirer_url, request, key, count=2,
    )

    # At least one result should succeed
    successes = [r for r in results if r["status_code"] == 200]
    assert len(successes) >= 1, f"Expected at least 1 success, got: {results}"

    assert_single_charge(api_client, key)
    assert_no_double_charge(api_client, key)


# ---------------------------------------------------------------------------
# Ten concurrent requests — exactly one charge
# ---------------------------------------------------------------------------

@pytest.mark.idempotency
@pytest.mark.race_condition
@pytest.mark.asyncio
async def test_ten_concurrent_requests_same_key_one_charge(
    mock_acquirer_url,
    api_client,
):
    """Fire 10 concurrent authorization requests with the same idempotency
    key.  The ledger must still contain exactly one processed transaction.
    """
    request = auth_request()
    key = str(uuid.uuid4())

    results = await fire_concurrent_authorizations(
        mock_acquirer_url, request, key, count=10,
    )

    successes = [r for r in results if r["status_code"] == 200]
    assert len(successes) >= 1, f"Expected at least 1 success, got: {results}"

    assert_single_charge(api_client, key)
    assert_no_double_charge(api_client, key)


# ---------------------------------------------------------------------------
# Rapid sequential requests — no delay between them
# ---------------------------------------------------------------------------

@pytest.mark.idempotency
@pytest.mark.race_condition
@pytest.mark.asyncio
async def test_rapid_sequential_requests_one_charge(
    mock_acquirer_url,
    api_client,
):
    """Send 5 requests as fast as possible in sequence (no artificial delay)
    with the same idempotency key.  Only one charge must be recorded.
    """
    request = auth_request()
    key = str(uuid.uuid4())

    import httpx

    results = []
    async with httpx.AsyncClient() as client:
        for i in range(5):
            resp = await client.post(
                f"{mock_acquirer_url}/v1/authorizations",
                json=request.model_dump(),
                headers={
                    "Idempotency-Key": key,
                    "X-Retry-Attempt": str(i),
                },
                timeout=10.0,
            )
            results.append(resp)

    # All should return 200
    for resp in results:
        assert resp.status_code == 200

    assert_single_charge(api_client, key)
    assert_no_double_charge(api_client, key)


# ---------------------------------------------------------------------------
# All concurrent responses share the same authorization_id
# ---------------------------------------------------------------------------

@pytest.mark.idempotency
@pytest.mark.race_condition
@pytest.mark.asyncio
async def test_concurrent_requests_all_get_identical_response(
    mock_acquirer_url,
    api_client,
):
    """All concurrent requests for the same key must resolve to the same
    ``authorization_id`` — proving they all received the same logical
    response (whether freshly processed or replayed from cache).
    """
    request = auth_request()
    key = str(uuid.uuid4())

    results = await fire_concurrent_authorizations(
        mock_acquirer_url, request, key, count=5,
    )

    successes = [r for r in results if r["status_code"] == 200]
    assert len(successes) >= 1, f"Expected at least 1 success, got: {results}"

    auth_ids = {r["body"]["authorization_id"] for r in successes}
    assert len(auth_ids) == 1, (
        f"Expected all responses to share a single authorization_id, "
        f"but found {len(auth_ids)}: {auth_ids}"
    )


# ---------------------------------------------------------------------------
# Slow processing + concurrent requests — still one charge
# ---------------------------------------------------------------------------

@pytest.mark.idempotency
@pytest.mark.race_condition
@pytest.mark.asyncio
async def test_concurrent_with_slow_processing_one_charge(
    mock_acquirer_url,
    api_client,
    configure_acquirer,
):
    """Configure a 2-second processing delay, then fire 5 concurrent
    requests with the same key.  The delay widens the race window, yet
    only one charge must be created.
    """
    configure_acquirer(response_delay_ms=2000)

    request = auth_request()
    key = str(uuid.uuid4())

    results = await fire_concurrent_authorizations(
        mock_acquirer_url, request, key, count=5, timeout=15.0,
    )

    successes = [r for r in results if r["status_code"] == 200]
    assert len(successes) >= 1, f"Expected at least 1 success, got: {results}"

    assert_single_charge(api_client, key)
    assert_no_double_charge(api_client, key)
