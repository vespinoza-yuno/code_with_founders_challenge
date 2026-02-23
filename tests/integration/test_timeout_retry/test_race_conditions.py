"""Race-condition and double-charge incident regression tests.

THIS IS THE MOST CRITICAL TEST FILE in the suite.  It reproduces the
double-charge bug that occurred in production:

    The acquirer PROCESSED the authorization and debited the customer, but
    the HTTP response was delayed past the gateway's client timeout.  The
    gateway, believing the request had failed, retried with the same payload.
    Because the acquirer did not enforce idempotency, the retry was treated
    as a *new* authorization — resulting in the customer being charged twice.

The fix: **enforce idempotency at the acquirer**.  When a retry arrives
with the same ``Idempotency-Key``, the acquirer must return the cached
response from the first (already-processed) request instead of processing
a second charge.

Tests in this file carry both ``@pytest.mark.race_condition`` and
``@pytest.mark.incident_regression`` markers.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest

from src.payment_gateway import PaymentGatewayClient, RetryPolicy
from tests.factories import auth_request
from tests.helpers.assertions import (
    assert_no_double_charge,
    assert_single_charge,
)
from tests.helpers.concurrency import fire_concurrent_authorizations

# ---------------------------------------------------------------------------
# THE FIX: idempotency prevents double charge when timeout_after_processing
# ---------------------------------------------------------------------------

@pytest.mark.race_condition
@pytest.mark.incident_regression
def test_timeout_after_processing_with_idempotency_single_charge(
    mock_acquirer_url, configure_acquirer, api_client
):
    """Reproduce the exact production scenario WITH the fix applied.

    1. Configure the acquirer to PROCESS the payment, then delay the HTTP
       response beyond the client timeout (``timeout_after_processing=True``).
    2. The gateway's first attempt times out at the client, but the acquirer
       has already debited the customer and stored the idempotency entry.
    3. The gateway retries with the same idempotency key.
    4. The acquirer recognises the replayed key and returns the cached
       response WITHOUT processing a second charge.
    5. **Result: exactly one charge.**
    """
    configure_acquirer(
        timeout_after_processing=True,
        response_delay_ms=15000,
        idempotency_mode="enforce",
    )

    policy = RetryPolicy(
        max_retries=2,
        timeout_ms=2000,
        base_delay_ms=100,
        jitter=False,
    )
    gateway = PaymentGatewayClient(
        acquirer_base_url=mock_acquirer_url,
        retry_policy=policy,
    )
    request = auth_request()
    key = str(uuid.uuid4())

    result = gateway.authorize(request, idempotency_key=key)

    # The retry should have succeeded via idempotency replay.
    assert result.success is True, (
        f"Expected the idempotency-protected retry to succeed. "
        f"Error: {result.final_error}"
    )
    assert result.was_idempotency_replay is True, (
        "The successful attempt should have been an idempotency replay"
    )

    # CRITICAL ASSERTION: only ONE charge in the ledger.
    assert_no_double_charge(api_client, key)
    assert_single_charge(api_client, key)


# ---------------------------------------------------------------------------
# THE BUG: no idempotency → double charge
# ---------------------------------------------------------------------------

@pytest.mark.race_condition
@pytest.mark.incident_regression
def test_timeout_after_processing_without_idempotency_double_charge(
    mock_acquirer_url, configure_acquirer, api_client
):
    """Reproduce the exact production bug WITHOUT the idempotency fix.

    Same scenario as above but with ``idempotency_mode="ignore"``.  The
    acquirer ignores the idempotency key on retries, processes EACH attempt
    as a new authorization, and the customer is double-charged.

    This test PROVES that the bug exists when idempotency is not enforced.

    Critically, the gateway never receives a 200 response (every attempt
    times out because ``timeout_after_processing`` delays the HTTP response).
    But the acquirer HAS processed every attempt — the customer is charged
    multiple times even though the gateway thinks the payment failed.
    This is the worst possible outcome: lost money AND no success signal.
    """
    configure_acquirer(
        timeout_after_processing=True,
        response_delay_ms=15000,
        idempotency_mode="ignore",
    )

    policy = RetryPolicy(
        max_retries=2,
        timeout_ms=2000,
        base_delay_ms=100,
        jitter=False,
    )
    gateway = PaymentGatewayClient(
        acquirer_base_url=mock_acquirer_url,
        retry_policy=policy,
    )
    request = auth_request()
    key = str(uuid.uuid4())

    result = gateway.authorize(request, idempotency_key=key)

    # The gateway reports FAILURE because every attempt timed out at the
    # client — the acquirer delayed the HTTP response past the timeout.
    assert result.success is False, (
        "Expected the gateway to report failure (all attempts timed out)"
    )
    assert result.total_attempts == 3, (
        f"Expected 3 attempts (1 + 2 retries), got {result.total_attempts}"
    )

    # BUG PROOF: the ledger should show MULTIPLE processed charges even
    # though the gateway thought it failed.  Without idempotency enforcement,
    # each retry is treated as a new authorization by the acquirer.
    # The customer was charged N times but the merchant has no success signal.
    transactions = api_client.get_transactions_for_key(key)
    processed = [t for t in transactions if t.get("was_actually_processed")]

    assert len(processed) >= 2, (
        f"BUG REPRODUCTION FAILED: Expected at least 2 processed transactions "
        f"(proving the double-charge bug), but found {len(processed)}. "
        f"Transactions: {transactions}"
    )


# ---------------------------------------------------------------------------
# Concurrent requests during slow processing → single charge
# ---------------------------------------------------------------------------

@pytest.mark.race_condition
@pytest.mark.incident_regression
def test_request_still_processing_when_retry_arrives(
    mock_acquirer_url, configure_acquirer, api_client
):
    """Send 3 concurrent requests with the same idempotency key while the
    acquirer has a 3-second processing delay.  Idempotency enforcement must
    ensure that only ONE authorization is created.
    """
    configure_acquirer(
        response_delay_ms=3000,
        idempotency_mode="enforce",
    )

    request = auth_request()
    key = str(uuid.uuid4())

    results = asyncio.run(
        fire_concurrent_authorizations(
            base_url=mock_acquirer_url,
            request=request,
            idempotency_key=key,
            count=3,
            timeout=10.0,
        )
    )

    # At least one request should have succeeded.
    successful = [r for r in results if r["status_code"] == 200]
    assert len(successful) >= 1, (
        f"Expected at least 1 successful response, got: {results}"
    )

    # All successful responses must share the same authorization_id.
    auth_ids = {r["body"]["authorization_id"] for r in successful if r["body"]}
    assert len(auth_ids) == 1, (
        f"Expected all responses to reference the same authorization, "
        f"got IDs: {auth_ids}"
    )

    # CRITICAL: only one charge in the ledger.
    assert_no_double_charge(api_client, key)
    assert_single_charge(api_client, key)


# ---------------------------------------------------------------------------
# Multiple concurrent retries during processing → single charge
# ---------------------------------------------------------------------------

@pytest.mark.race_condition
@pytest.mark.incident_regression
def test_multiple_concurrent_retries_during_processing(
    mock_acquirer_url, configure_acquirer, api_client
):
    """Fire 5 concurrent requests with the same idempotency key against a
    slow acquirer.  Despite the thundering herd, only one charge must appear
    in the ledger.
    """
    configure_acquirer(
        response_delay_ms=3000,
        idempotency_mode="enforce",
    )

    request = auth_request()
    key = str(uuid.uuid4())

    results = asyncio.run(
        fire_concurrent_authorizations(
            base_url=mock_acquirer_url,
            request=request,
            idempotency_key=key,
            count=5,
            timeout=10.0,
        )
    )

    # At least one request should have succeeded.
    successful = [r for r in results if r["status_code"] == 200]
    assert len(successful) >= 1, (
        f"Expected at least 1 successful response out of 5, got: "
        f"{[r['status_code'] for r in results]}"
    )

    # CRITICAL: exactly one processed charge.
    assert_no_double_charge(api_client, key)
    assert_single_charge(api_client, key)


# ---------------------------------------------------------------------------
# Explicit: overlapping request before first response → single charge
# ---------------------------------------------------------------------------

@pytest.mark.race_condition
@pytest.mark.incident_regression
def test_idempotency_prevents_double_charge_under_race(
    mock_acquirer_url, configure_acquirer, api_client
):
    """Simulate the scenario where the gateway sends a request, and BEFORE
    the acquirer responds, a second request with the same idempotency key
    arrives (e.g., due to an aggressive retry or a duplicate submission).

    With idempotency enforced, the second request must return the cached
    result from the first — never a second charge.
    """
    configure_acquirer(
        response_delay_ms=2000,
        idempotency_mode="enforce",
    )

    request = auth_request()
    key = str(uuid.uuid4())

    # Fire two overlapping requests.  The first will take 2 seconds; the
    # second arrives immediately and should hit the idempotency cache (or
    # wait for the first to finish if the acquirer implements locking).
    results = asyncio.run(
        fire_concurrent_authorizations(
            base_url=mock_acquirer_url,
            request=request,
            idempotency_key=key,
            count=2,
            timeout=10.0,
        )
    )

    successful = [r for r in results if r["status_code"] == 200]
    assert len(successful) >= 1, (
        f"Expected at least 1 successful response, got: {results}"
    )

    # If both responded 200, they must share the same authorization_id.
    if len(successful) == 2:
        assert successful[0]["body"]["authorization_id"] == successful[1]["body"]["authorization_id"], (
            "Both responses returned 200 but with different authorization IDs — "
            "idempotency was NOT enforced"
        )

    # CRITICAL: exactly one processed charge in the ledger.
    assert_no_double_charge(api_client, key)
    assert_single_charge(api_client, key)
