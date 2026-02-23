"""Retry exhaustion tests.

Verifies the behavior of the ``PaymentGatewayClient`` when every attempt
fails: all timeouts, all 500s, etc.  Ensures that:

- The result clearly indicates failure with an informative error message.
- The total number of attempts matches the configured policy (original + retries).
- Wall-clock time is bounded (no infinite loops / runaway retries).
- No orphaned "authorized" transactions are left in the ledger after the
  gateway gives up.
"""

from __future__ import annotations

import uuid

import pytest

from src.payment_gateway import PaymentGatewayClient, RetryPolicy
from tests.factories import auth_request

# ---------------------------------------------------------------------------
# All attempts timeout → clear error
# ---------------------------------------------------------------------------

@pytest.mark.retry
def test_all_timeouts_returns_error(mock_acquirer_url, configure_acquirer):
    """When the acquirer never responds (all attempts timeout) the gateway
    must return ``success=False`` with a ``final_error`` that mentions
    "timeout".
    """
    configure_acquirer(timeout_on_all_attempts=True)

    policy = RetryPolicy(
        max_retries=3,
        timeout_ms=1000,
        base_delay_ms=50,
        jitter=False,
    )
    gateway = PaymentGatewayClient(
        acquirer_base_url=mock_acquirer_url,
        retry_policy=policy,
    )
    request = auth_request()
    key = str(uuid.uuid4())

    result = gateway.authorize(request, idempotency_key=key)

    assert result.success is False
    assert result.final_error is not None
    assert "timeout" in result.final_error.lower(), (
        f"Expected final_error to mention 'timeout', got: {result.final_error}"
    )
    # Every attempt should have timed out.
    for attempt in result.attempts:
        assert attempt.timed_out is True, (
            f"Attempt {attempt.attempt_number} did not record a timeout"
        )


# ---------------------------------------------------------------------------
# All attempts return HTTP 500 → clear error
# ---------------------------------------------------------------------------

@pytest.mark.retry
def test_all_500s_returns_error(mock_acquirer_url, configure_acquirer):
    """When the acquirer always returns HTTP 500, the gateway must exhaust
    its retries and report failure.
    """
    configure_acquirer(force_http_status=500)

    policy = RetryPolicy(
        max_retries=2,
        timeout_ms=5000,
        base_delay_ms=50,
        jitter=False,
    )
    gateway = PaymentGatewayClient(
        acquirer_base_url=mock_acquirer_url,
        retry_policy=policy,
    )
    request = auth_request()
    key = str(uuid.uuid4())

    result = gateway.authorize(request, idempotency_key=key)

    assert result.success is False
    assert result.final_error is not None
    # Every attempt should have seen HTTP 500.
    for attempt in result.attempts:
        assert attempt.http_status == 500, (
            f"Attempt {attempt.attempt_number} had status {attempt.http_status}, "
            f"expected 500"
        )


# ---------------------------------------------------------------------------
# Total attempts = 1 original + max_retries
# ---------------------------------------------------------------------------

@pytest.mark.retry
def test_total_attempts_matches_config(mock_acquirer_url, configure_acquirer):
    """With ``max_retries=3`` the total number of attempts must be exactly 4
    (1 original + 3 retries).
    """
    configure_acquirer(timeout_on_all_attempts=True)

    policy = RetryPolicy(
        max_retries=3,
        timeout_ms=1000,
        base_delay_ms=50,
        jitter=False,
    )
    gateway = PaymentGatewayClient(
        acquirer_base_url=mock_acquirer_url,
        retry_policy=policy,
    )
    request = auth_request()
    key = str(uuid.uuid4())

    result = gateway.authorize(request, idempotency_key=key)

    assert result.success is False
    assert result.total_attempts == 4, (
        f"Expected 4 total attempts (1 + max_retries=3), "
        f"got {result.total_attempts}"
    )
    assert len(result.attempts) == 4, (
        f"Expected 4 attempt records, got {len(result.attempts)}"
    )


# ---------------------------------------------------------------------------
# Elapsed time is bounded
# ---------------------------------------------------------------------------

@pytest.mark.retry
def test_retry_timing_bounded(mock_acquirer_url, configure_acquirer):
    """The total elapsed time must be reasonable: bounded by
    (max_retries + 1) * timeout_ms + sum of delays.  It must NOT be
    infinite or absurdly large (which would indicate a retry loop bug).
    """
    configure_acquirer(timeout_on_all_attempts=True)

    policy = RetryPolicy(
        max_retries=2,
        timeout_ms=1000,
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

    assert result.success is False

    # Calculate theoretical maximum:
    # 3 timeouts * 1000ms = 3000ms
    # 2 delays: base_delay * 2^0 + base_delay * 2^1 = 100 + 200 = 300ms
    # Total upper bound ~ 3300ms + some overhead
    max_expected_ms = (
        (policy.max_retries + 1) * policy.timeout_ms
        + sum(
            policy.base_delay_ms * (policy.backoff_multiplier ** i)
            for i in range(policy.max_retries)
        )
        + 2000  # generous overhead for scheduling, network, etc.
    )

    assert result.elapsed_ms > 0, "Elapsed time must be positive"
    assert result.elapsed_ms < max_expected_ms, (
        f"Elapsed time {result.elapsed_ms:.0f}ms exceeds theoretical max "
        f"{max_expected_ms:.0f}ms — possible retry loop bug"
    )


# ---------------------------------------------------------------------------
# No orphaned "authorized" transactions after exhaustion
# ---------------------------------------------------------------------------

@pytest.mark.retry
def test_no_orphaned_transactions_after_exhaustion(
    mock_acquirer_url, configure_acquirer, api_client
):
    """When all attempts timeout (without the acquirer processing anything),
    the ledger must contain zero "authorized" transactions for this key.
    The acquirer never completed processing, so nothing should be recorded.
    """
    configure_acquirer(timeout_on_all_attempts=True)

    policy = RetryPolicy(
        max_retries=2,
        timeout_ms=1000,
        base_delay_ms=50,
        jitter=False,
    )
    gateway = PaymentGatewayClient(
        acquirer_base_url=mock_acquirer_url,
        retry_policy=policy,
    )
    request = auth_request()
    key = str(uuid.uuid4())

    result = gateway.authorize(request, idempotency_key=key)

    assert result.success is False

    # The acquirer should NOT have any authorized transactions — it never
    # got past the sleep in ``timeout_on_all_attempts``.
    transactions = api_client.get_transactions_for_key(key)
    authorized = [
        t for t in transactions
        if t.get("status") == "authorized" and t.get("was_actually_processed")
    ]
    assert len(authorized) == 0, (
        f"Expected 0 authorized transactions after total timeout exhaustion, "
        f"found {len(authorized)}. This means the acquirer processed a "
        f"request even though timeout_on_all_attempts was enabled."
    )
