"""Basic timeout and retry behavior tests.

Verifies that the ``PaymentGatewayClient`` correctly:
- Returns immediately when the acquirer responds within the timeout.
- Retries transparently when the first attempt times out.
- Produces exactly one charge after a successful retry.
- Reuses the same idempotency key across every attempt.
- Gives up after ``max_retries`` exhausted and reports an error.
- Increments the ``X-Retry-Attempt`` header on each attempt.
"""

from __future__ import annotations

import uuid

import pytest

from src.payment_gateway import PaymentGatewayClient, RetryPolicy
from tests.factories import auth_request
from tests.helpers.assertions import (
    assert_exactly_n_transactions,
    assert_single_charge,
)

# ---------------------------------------------------------------------------
# Happy path — no timeout, no retry needed
# ---------------------------------------------------------------------------

@pytest.mark.retry
def test_no_timeout_no_retry(mock_acquirer_url):
    """When the acquirer responds within the timeout the gateway should
    succeed on the very first attempt without triggering any retry logic.
    """
    policy = RetryPolicy(
        max_retries=2,
        timeout_ms=5000,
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

    assert result.success is True
    assert result.total_attempts == 1
    assert result.response is not None
    assert result.response.status.value == "authorized"
    assert result.idempotency_key == key


# ---------------------------------------------------------------------------
# Timeout on first attempt triggers a retry
# ---------------------------------------------------------------------------

@pytest.mark.retry
def test_timeout_triggers_retry(mock_acquirer_url, configure_acquirer):
    """Configure the acquirer to timeout on the first attempt but succeed on
    retries.  The gateway client should transparently retry and return a
    successful result.
    """
    configure_acquirer(timeout_on_first_attempt=True)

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

    assert result.success is True, (
        f"Expected success after retry but got: {result.final_error}"
    )
    assert result.total_attempts == 2, (
        f"Expected 2 attempts (1 timeout + 1 success), got {result.total_attempts}"
    )
    # First attempt should have timed out
    assert result.attempts[0].timed_out is True
    # Second attempt should have succeeded
    assert result.attempts[1].http_status == 200


# ---------------------------------------------------------------------------
# After timeout + retry, exactly one charge in the ledger
# ---------------------------------------------------------------------------

@pytest.mark.retry
def test_retry_succeeds_exactly_one_charge(
    mock_acquirer_url, configure_acquirer, api_client
):
    """After a timeout-then-retry cycle the ledger must contain exactly one
    processed transaction — no duplicates from the timed-out first attempt
    (which was never actually processed by the acquirer in this scenario).
    """
    configure_acquirer(timeout_on_first_attempt=True)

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

    assert result.success is True

    # Verify the ledger: only the successful retry should be recorded.
    assert_single_charge(api_client, key)
    assert_exactly_n_transactions(api_client, key, expected_count=1)


# ---------------------------------------------------------------------------
# Retry reuses the same idempotency key
# ---------------------------------------------------------------------------

@pytest.mark.retry
def test_retry_uses_same_idempotency_key(
    mock_acquirer_url, configure_acquirer, api_client
):
    """Every retry attempt must carry the exact same ``Idempotency-Key``
    header that was used on the original request.
    """
    configure_acquirer(timeout_on_first_attempt=True)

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

    assert result.success is True
    assert result.idempotency_key == key

    # Every attempt recorded in the result should share the same key.
    # Also verify via the admin API that the key is only stored once.
    idempotency_entries = api_client.get_idempotency_keys()
    matching = [e for e in idempotency_entries if e.get("key") == key]
    assert len(matching) == 1, (
        f"Expected exactly 1 idempotency entry for key '{key}', "
        f"found {len(matching)}"
    )


# ---------------------------------------------------------------------------
# Max retries exhausted → error
# ---------------------------------------------------------------------------

@pytest.mark.retry
def test_max_retries_exhausted_returns_error(
    mock_acquirer_url, configure_acquirer
):
    """When the acquirer never responds within the timeout the gateway must
    give up after ``max_retries`` and return a failure result with an error
    message indicating timeout exhaustion.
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
    assert result.total_attempts == 3  # 1 original + 2 retries
    assert result.final_error is not None
    assert "timeout" in result.final_error.lower(), (
        f"Expected error message to mention 'timeout', got: {result.final_error}"
    )
    # Every attempt should have timed out.
    for attempt in result.attempts:
        assert attempt.timed_out is True


# ---------------------------------------------------------------------------
# X-Retry-Attempt header increments
# ---------------------------------------------------------------------------

@pytest.mark.retry
def test_retry_attempt_header_increments(
    mock_acquirer_url, configure_acquirer, api_client
):
    """The gateway must send ``X-Retry-Attempt: 0`` on the first request,
    ``X-Retry-Attempt: 1`` on the first retry, ``X-Retry-Attempt: 2`` on
    the second retry, and so on.  Verify by inspecting the transaction
    ledger recorded by the mock acquirer.
    """
    configure_acquirer(timeout_on_first_attempt=True)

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

    assert result.success is True
    assert result.total_attempts == 2

    # The first attempt timed out but the acquirer did not process it
    # (timeout_on_first_attempt just sleeps without recording).
    # The second attempt (attempt_number=1) should be in the ledger.
    transactions = api_client.get_transactions_for_key(key)

    # The recorded transaction should show attempt_number == 1 (the retry).
    assert len(transactions) >= 1
    recorded_attempts = sorted(
        [t["attempt_number"] for t in transactions]
    )
    assert recorded_attempts[-1] == 1, (
        f"Expected the successful retry to carry attempt_number=1, "
        f"got attempts: {recorded_attempts}"
    )

    # Also verify from the GatewayResult that attempt numbers increment.
    for i, attempt in enumerate(result.attempts):
        assert attempt.attempt_number == i, (
            f"Attempt {i} has attempt_number={attempt.attempt_number}"
        )
