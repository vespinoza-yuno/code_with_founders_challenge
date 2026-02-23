"""HTTP status code handling tests for the gateway retry logic.

Verifies that the ``PaymentGatewayClient`` correctly distinguishes between
retryable and non-retryable HTTP responses from the acquirer:

- **Retryable** (5xx and 429): the gateway should retry up to ``max_retries``.
- **Non-retryable** (4xx client errors): the gateway must NOT retry and
  should immediately return the failure.
- **Hard declines** (e.g. stolen_card): the gateway must NOT retry even when
  the HTTP status is 200 — the decline reason itself is non-retryable.
"""

from __future__ import annotations

import uuid

import pytest

from src.payment_gateway import PaymentGatewayClient, RetryPolicy
from tests.factories import auth_request

# ---------------------------------------------------------------------------
# Shared policy — deterministic (no jitter), generous retries
# ---------------------------------------------------------------------------

def _retryable_policy() -> RetryPolicy:
    """Policy with 2 retries and a short timeout for test speed."""
    return RetryPolicy(
        max_retries=2,
        timeout_ms=5000,
        base_delay_ms=100,
        jitter=False,
    )


# =========================================================================
# Retryable HTTP statuses — gateway SHOULD retry
# =========================================================================

@pytest.mark.timeout_scenario
def test_http_504_triggers_retry(mock_acquirer_url, configure_acquirer):
    """HTTP 504 (Gateway Timeout) is a retryable status.  The gateway must
    retry and the total attempts should exceed 1.
    """
    configure_acquirer(force_http_status=504)

    gateway = PaymentGatewayClient(
        acquirer_base_url=mock_acquirer_url,
        retry_policy=_retryable_policy(),
    )
    request = auth_request()
    key = str(uuid.uuid4())

    result = gateway.authorize(request, idempotency_key=key)

    assert result.success is False
    assert result.total_attempts == 3, (
        f"Expected 3 attempts (1 + 2 retries) for HTTP 504, got {result.total_attempts}"
    )


@pytest.mark.timeout_scenario
def test_http_503_triggers_retry(mock_acquirer_url, configure_acquirer):
    """HTTP 503 (Service Unavailable) is a retryable status."""
    configure_acquirer(force_http_status=503)

    gateway = PaymentGatewayClient(
        acquirer_base_url=mock_acquirer_url,
        retry_policy=_retryable_policy(),
    )
    request = auth_request()
    key = str(uuid.uuid4())

    result = gateway.authorize(request, idempotency_key=key)

    assert result.success is False
    assert result.total_attempts == 3, (
        f"Expected 3 attempts for HTTP 503, got {result.total_attempts}"
    )


@pytest.mark.timeout_scenario
def test_http_500_triggers_retry(mock_acquirer_url, configure_acquirer):
    """HTTP 500 (Internal Server Error) is a retryable status."""
    configure_acquirer(force_http_status=500)

    gateway = PaymentGatewayClient(
        acquirer_base_url=mock_acquirer_url,
        retry_policy=_retryable_policy(),
    )
    request = auth_request()
    key = str(uuid.uuid4())

    result = gateway.authorize(request, idempotency_key=key)

    assert result.success is False
    assert result.total_attempts == 3, (
        f"Expected 3 attempts for HTTP 500, got {result.total_attempts}"
    )


@pytest.mark.timeout_scenario
def test_http_429_triggers_retry(mock_acquirer_url, configure_acquirer):
    """HTTP 429 (Too Many Requests) is a retryable status."""
    configure_acquirer(force_http_status=429)

    gateway = PaymentGatewayClient(
        acquirer_base_url=mock_acquirer_url,
        retry_policy=_retryable_policy(),
    )
    request = auth_request()
    key = str(uuid.uuid4())

    result = gateway.authorize(request, idempotency_key=key)

    assert result.success is False
    assert result.total_attempts == 3, (
        f"Expected 3 attempts for HTTP 429, got {result.total_attempts}"
    )


# =========================================================================
# Non-retryable HTTP statuses — gateway must NOT retry
# =========================================================================

@pytest.mark.timeout_scenario
def test_http_400_does_not_retry(mock_acquirer_url, configure_acquirer):
    """HTTP 400 (Bad Request) is a client error.  The gateway must NOT retry
    and should return the failure after a single attempt.
    """
    configure_acquirer(force_http_status=400)

    gateway = PaymentGatewayClient(
        acquirer_base_url=mock_acquirer_url,
        retry_policy=_retryable_policy(),
    )
    request = auth_request()
    key = str(uuid.uuid4())

    result = gateway.authorize(request, idempotency_key=key)

    assert result.success is False
    assert result.total_attempts == 1, (
        f"Expected exactly 1 attempt for HTTP 400 (no retry), got {result.total_attempts}"
    )
    assert result.http_status == 400


@pytest.mark.timeout_scenario
def test_http_401_does_not_retry(mock_acquirer_url, configure_acquirer):
    """HTTP 401 (Unauthorized) is a client error — no retry."""
    configure_acquirer(force_http_status=401)

    gateway = PaymentGatewayClient(
        acquirer_base_url=mock_acquirer_url,
        retry_policy=_retryable_policy(),
    )
    request = auth_request()
    key = str(uuid.uuid4())

    result = gateway.authorize(request, idempotency_key=key)

    assert result.success is False
    assert result.total_attempts == 1, (
        f"Expected exactly 1 attempt for HTTP 401 (no retry), got {result.total_attempts}"
    )
    assert result.http_status == 401


@pytest.mark.timeout_scenario
def test_http_422_does_not_retry(mock_acquirer_url, configure_acquirer):
    """HTTP 422 (Unprocessable Entity) is a client error — no retry."""
    configure_acquirer(force_http_status=422)

    gateway = PaymentGatewayClient(
        acquirer_base_url=mock_acquirer_url,
        retry_policy=_retryable_policy(),
    )
    request = auth_request()
    key = str(uuid.uuid4())

    result = gateway.authorize(request, idempotency_key=key)

    assert result.success is False
    assert result.total_attempts == 1, (
        f"Expected exactly 1 attempt for HTTP 422 (no retry), got {result.total_attempts}"
    )
    assert result.http_status == 422


# =========================================================================
# Hard decline — gateway must NOT retry even though HTTP 200
# =========================================================================

@pytest.mark.timeout_scenario
def test_declined_with_hard_reason_does_not_retry(
    mock_acquirer_url, configure_acquirer
):
    """A 200 response with ``status=declined`` and a hard decline reason
    (e.g. ``stolen_card``) must NOT be retried.  Retrying a hard decline is
    pointless and wastes acquirer capacity.
    """
    configure_acquirer(
        force_status="declined",
        force_decline_reason="stolen_card",
    )

    gateway = PaymentGatewayClient(
        acquirer_base_url=mock_acquirer_url,
        retry_policy=_retryable_policy(),
    )
    request = auth_request()
    key = str(uuid.uuid4())

    result = gateway.authorize(request, idempotency_key=key)

    assert result.success is False
    assert result.total_attempts == 1, (
        f"Expected exactly 1 attempt for a hard decline (stolen_card), "
        f"got {result.total_attempts}"
    )
    assert result.http_status == 200
    assert result.response is not None
    assert result.response.status.value == "declined"
    assert result.response.decline_reason is not None
    assert result.response.decline_reason.value == "stolen_card"
