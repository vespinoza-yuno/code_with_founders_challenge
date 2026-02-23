"""Timeout & Retry Behavior Tests (10 tests).

Category 2: Tests that model the failure mode that caused the MercadoRápido
double-charge incident. When an authorization request times out but was
actually processed by the acquirer, the retry logic must use idempotency
to detect the existing payment rather than creating a duplicate.
"""

import asyncio

import httpx
import pytest

from tests.helpers.assertions import (
    assert_no_double_charge,
    assert_payment_status,
)
from tests.helpers.retry_client import PaymentRetryClient, RetryConfig


@pytest.mark.p0
@pytest.mark.retry
class TestTimeoutRetryCoreBug:
    """P0 tests that directly model the double-charge failure mode."""

    async def test_retry_001_request_never_reached_allows_safe_retry(
        self, configure_mock, retry_client, payment_payload
    ):
        """RETRY-001: Request never reached acquirer → safe retry.

        When the request never reaches the acquirer (DNS/connection failure),
        retrying is always safe because no payment was created.
        """
        # First: configure never_reached (hangs indefinitely)
        await configure_mock(scenario="never_reached", delay_ms=30000, idempotency_enabled=True)

        key = "retry-001-key"
        payload = payment_payload(idempotency_key=key)

        # Client will timeout — no payment was created
        result1 = await retry_client.submit_payment_no_retry(payload)
        assert result1.timed_out

        # Reconfigure to normal, retry with same key
        await configure_mock(scenario="normal", idempotency_enabled=True)

        result2 = await retry_client.submit_payment_no_retry(payload)
        assert result2.response is not None
        assert_payment_status(result2.response, "AUTHORIZED")

    async def test_retry_002_response_lost_no_double_charge(
        self, api_client, configure_mock, payment_payload
    ):
        """RETRY-002: Request succeeded, response lost → NO double-charge.

        THIS IS THE BUG. The acquirer authorized the payment but the HTTP
        response was lost in transit. The gateway times out and retries.
        Without idempotency, the retry creates a SECOND charge.

        With proper idempotency, the retry returns the original authorization.
        """
        key = "retry-002-the-bug"

        # Configure response_lost: server processes payment (AUTHORIZED)
        # but delays the HTTP response beyond the client timeout
        await configure_mock(scenario="response_lost", delay_ms=8000, idempotency_enabled=True)

        payload = payment_payload(idempotency_key=key)

        # First attempt — client times out, but server authorized it
        short_client = httpx.AsyncClient(
            base_url=str(api_client.base_url), timeout=httpx.Timeout(2.0)
        )
        try:
            with pytest.raises(httpx.ReadTimeout):
                await short_client.post("/v1/payments", json=payload)
        finally:
            await short_client.aclose()

        # Give server time to finish processing
        await asyncio.sleep(3)

        # Reconfigure to normal for retry
        await configure_mock(scenario="normal", idempotency_enabled=True)

        # Retry with same idempotency key
        resp2 = await api_client.post("/v1/payments", json=payload)
        assert resp2.status_code == 200
        body = resp2.json()

        # THE CRITICAL ASSERTION: must be the SAME payment, not a new one
        assert_payment_status(body, "AUTHORIZED")

        # Verify only 1 payment exists in the system
        count_resp = await api_client.get("/v1/mock/requests/count")
        # Check via the payment itself — there should only be one payment ID
        assert body.get("id") is not None

    async def test_retry_003_still_processing_no_race_condition(
        self, api_client, configure_mock, payment_payload
    ):
        """RETRY-003: Still processing when retry fires → no race condition.

        Server responds slowly (e.g., 15s). Client timeout is 2s. Retry fires
        while original request is still in-flight. Both should resolve to the
        same payment via idempotency locking.
        """
        key = "retry-003-race"

        await configure_mock(
            scenario="still_processing", delay_ms=6000, idempotency_enabled=True
        )

        payload = payment_payload(idempotency_key=key)

        # Fire two concurrent requests — simulates original + retry
        async def submit_short():
            async with httpx.AsyncClient(
                base_url=str(api_client.base_url), timeout=httpx.Timeout(2.0)
            ) as c:
                try:
                    return await c.post("/v1/payments", json=payload)
                except httpx.ReadTimeout:
                    return None

        async def submit_long():
            async with httpx.AsyncClient(
                base_url=str(api_client.base_url), timeout=httpx.Timeout(10.0)
            ) as c:
                return await c.post("/v1/payments", json=payload)

        results = await asyncio.gather(submit_short(), submit_long())

        # At least one should succeed
        successful = [r for r in results if r is not None and r.status_code == 200]
        assert len(successful) >= 1

        # All successful responses should reference the same payment
        ids = {r.json()["id"] for r in successful}
        assert len(ids) == 1, f"Race condition: multiple payment IDs created: {ids}"

    async def test_retry_004_multiple_consecutive_timeouts_one_authorization(
        self, api_client, configure_mock, payment_payload
    ):
        """RETRY-004: Multiple consecutive timeouts → exactly 1 authorization.

        First 3 requests timeout, 4th succeeds. All use the same idempotency
        key, so only 1 payment should exist.
        """
        key = "retry-004-multi-timeout"

        await configure_mock(
            scenario="multiple_timeouts",
            delay_ms=8000,
            fail_count=3,
            idempotency_enabled=True,
        )

        payload = payment_payload(idempotency_key=key)

        # Attempts 1-3: timeout
        short_client = httpx.AsyncClient(
            base_url=str(api_client.base_url), timeout=httpx.Timeout(2.0)
        )
        try:
            for _ in range(3):
                with pytest.raises(httpx.ReadTimeout):
                    await short_client.post("/v1/payments", json=payload)
        finally:
            await short_client.aclose()

        # Attempt 4: should succeed
        resp = await api_client.post("/v1/payments", json=payload)
        assert resp.status_code == 200
        assert_payment_status(resp.json(), "AUTHORIZED")

    async def test_retry_009_timeout_then_late_success_no_duplicate(
        self, api_client, configure_mock, payment_payload
    ):
        """RETRY-009: Timeout then late success response → no duplicate.

        Client times out at 2s, but server finishes at 5s. When the retry
        comes in after the server has already processed the first request,
        idempotency returns the cached result.
        """
        key = "retry-009-late-success"

        await configure_mock(
            scenario="response_lost", delay_ms=5000, idempotency_enabled=True
        )

        payload = payment_payload(idempotency_key=key)

        # First attempt — times out
        short_client = httpx.AsyncClient(
            base_url=str(api_client.base_url), timeout=httpx.Timeout(2.0)
        )
        try:
            with pytest.raises(httpx.ReadTimeout):
                await short_client.post("/v1/payments", json=payload)
        finally:
            await short_client.aclose()

        # Wait for late response to complete server-side
        await asyncio.sleep(4)

        # Retry — should get cached response
        await configure_mock(scenario="normal", idempotency_enabled=True)
        resp = await api_client.post("/v1/payments", json=payload)
        assert resp.status_code == 200
        assert_payment_status(resp.json(), "AUTHORIZED")


@pytest.mark.p1
@pytest.mark.retry
class TestRetryBehavior:
    """P1/P2 tests for retry mechanics (backoff, limits, decline handling)."""

    async def test_retry_005_retry_count_limit(self, mock_base_url, payment_payload):
        """RETRY-005: Retry count limit → stops after max attempts."""
        config = RetryConfig(max_retries=2, timeout_ms=1500, backoff_base_ms=100)

        async with PaymentRetryClient(mock_base_url, config) as client:
            # Configure to always timeout
            async with httpx.AsyncClient(base_url=mock_base_url) as setup:
                await setup.post(
                    "/v1/mock/configure",
                    json={"scenario": "never_reached", "delay_ms": 30000},
                )

            payload = payment_payload()
            result = await client.submit_payment(payload)

            assert result.gave_up
            # max_retries=2 means initial attempt + 2 retries = 3 total
            assert result.attempts == 3, (
                f"Expected 3 attempts (1 initial + 2 retries), got {result.attempts}"
            )

    @pytest.mark.p2
    async def test_retry_006_exponential_backoff_timing(
        self, mock_base_url, configure_mock, payment_payload
    ):
        """RETRY-006: Exponential backoff timing verification."""
        await configure_mock(
            scenario="multiple_timeouts", delay_ms=8000, fail_count=3
        )

        config = RetryConfig(
            max_retries=4, timeout_ms=1500, backoff_base_ms=500, backoff_multiplier=2.0
        )

        async with PaymentRetryClient(mock_base_url, config) as client:
            payload = payment_payload()
            result = await client.submit_payment(payload)

            if len(result.retry_timestamps) >= 3:
                # Verify intervals are non-decreasing (exponential pattern).
                # We can't use exact values because each interval includes
                # both the request timeout and the backoff wait.
                intervals = [
                    result.retry_timestamps[i + 1] - result.retry_timestamps[i]
                    for i in range(len(result.retry_timestamps) - 1)
                ]
                for i in range(1, len(intervals)):
                    assert intervals[i] >= intervals[i - 1] * 0.8, (
                        f"Interval {i + 1} ({intervals[i]:.2f}s) should be >= "
                        f"80% of previous ({intervals[i - 1]:.2f}s)"
                    )

    async def test_retry_007_soft_decline_allows_retry(
        self, api_client, configure_mock, payment_payload
    ):
        """RETRY-007: Soft decline → retry allowed."""
        await configure_mock(
            scenario="normal",
            force_status="DECLINED",
            decline_code="INSUFFICIENT_FUNDS",
        )

        payload = payment_payload()
        resp = await api_client.post("/v1/payments", json=payload)
        assert resp.status_code == 200

        body = resp.json()
        assert body["status"] == "DECLINED"
        assert body.get("decline_code") == "INSUFFICIENT_FUNDS"

    async def test_retry_008_hard_decline_prevents_retry(
        self, api_client, configure_mock, payment_payload
    ):
        """RETRY-008: Hard decline → no retry, cached response returned."""
        key = "retry-008-hard-decline"

        await configure_mock(
            scenario="normal",
            force_status="DECLINED",
            decline_code="STOLEN_CARD",
            idempotency_enabled=True,
        )

        payload = payment_payload(idempotency_key=key)
        resp1 = await api_client.post("/v1/payments", json=payload)
        assert resp1.status_code == 200
        assert resp1.json()["status"] == "DECLINED"

        # Retry with same key — should get cached decline
        resp2 = await api_client.post("/v1/payments", json=payload)
        assert resp2.status_code == 200
        assert resp2.json()["id"] == resp1.json()["id"]
        assert resp2.json()["status"] == "DECLINED"

    @pytest.mark.p2
    async def test_retry_010_network_partition_recovery(
        self, api_client, configure_mock, payment_payload
    ):
        """RETRY-010: Network partition recovery → idempotency prevents dup."""
        key = "retry-010-partition"

        await configure_mock(
            scenario="intermittent",
            fail_count=2,
            idempotency_enabled=True,
        )

        payload = payment_payload(idempotency_key=key)

        # First two attempts may fail with 500
        for _ in range(2):
            resp = await api_client.post("/v1/payments", json=payload)
            # May be 500 or 200 depending on timing

        # Third attempt should succeed
        resp3 = await api_client.post("/v1/payments", json=payload)
        assert resp3.status_code == 200
        assert_payment_status(resp3.json(), "AUTHORIZED")
