"""Idempotency Enforcement Tests (10 tests).

Category 1: Tests that verify idempotency key handling to prevent double charges.
Tests IDEMP-001 through IDEMP-010.

These tests directly catch the MercadoRápido double-charge incident:
when a timeout triggers a retry, proper idempotency enforcement ensures
only one payment is created.
"""

import asyncio

import httpx
import pytest

from tests.helpers.assertions import (
    assert_conflict_response,
    assert_idempotent_responses,
    assert_no_double_charge,
    assert_payment_status,
    assert_single_payment,
)


@pytest.mark.p0
@pytest.mark.idempotency
class TestIdempotencyCoreDeduplication:
    """P0 tests that directly catch the double-charge bug."""

    async def test_idemp_001_same_key_same_payload_returns_cached_result(
        self, api_client, payment_payload
    ):
        """IDEMP-001: Same key + same payload → cached result, one charge."""
        key = "idemp-001-test"
        payload = payment_payload(idempotency_key=key)

        resp1 = await api_client.post("/v1/payments", json=payload)
        resp2 = await api_client.post("/v1/payments", json=payload)

        assert resp1.status_code == 200
        assert resp2.status_code == 200

        body1 = resp1.json()
        body2 = resp2.json()

        assert_idempotent_responses(body1, body2)
        assert_payment_status(body1, "AUTHORIZED")

    async def test_idemp_002_same_key_different_amount_returns_409(
        self, api_client, payment_payload
    ):
        """IDEMP-002: Same key + different amount → 409 Conflict."""
        key = "idemp-002-test"

        payload1 = payment_payload(amount="100.00", idempotency_key=key)
        payload2 = payment_payload(amount="200.00", idempotency_key=key)

        resp1 = await api_client.post("/v1/payments", json=payload1)
        assert resp1.status_code == 200

        resp2 = await api_client.post("/v1/payments", json=payload2)
        assert_conflict_response(resp2.status_code, resp2.json())

    async def test_idemp_003_same_key_different_currency_returns_409(
        self, api_client, payment_payload
    ):
        """IDEMP-003: Same key + different currency → 409 Conflict."""
        key = "idemp-003-test"

        payload1 = payment_payload(amount="100.00", currency="USD", idempotency_key=key)
        payload2 = payment_payload(amount="100.00", currency="EUR", idempotency_key=key)

        resp1 = await api_client.post("/v1/payments", json=payload1)
        assert resp1.status_code == 200

        resp2 = await api_client.post("/v1/payments", json=payload2)
        assert_conflict_response(resp2.status_code, resp2.json())

    async def test_idemp_008_key_reuse_after_timeout_resolves_correctly(
        self, api_client, configure_mock, payment_payload
    ):
        """IDEMP-008: Key reuse after timeout → correct resolution.

        Simulates the exact MercadoRápido bug: payment times out but was
        actually processed. Retrying with the same idempotency key should
        return the original authorized payment, not create a new one.
        """
        key = "idemp-008-test"

        # Configure response_lost: server processes payment but delays HTTP response
        await configure_mock(scenario="response_lost", delay_ms=8000, idempotency_enabled=True)

        payload = payment_payload(idempotency_key=key)

        # First request will timeout on client side
        short_client = httpx.AsyncClient(
            base_url=api_client.base_url, timeout=httpx.Timeout(2.0)
        )
        try:
            with pytest.raises(httpx.ReadTimeout):
                await short_client.post("/v1/payments", json=payload)
        finally:
            await short_client.aclose()

        # Wait for server to finish processing the delayed request
        await asyncio.sleep(3)

        # Reconfigure to normal mode for the retry
        await configure_mock(scenario="normal", idempotency_enabled=True)

        # Retry with the same key — should get the cached AUTHORIZED response
        resp2 = await api_client.post("/v1/payments", json=payload)
        assert resp2.status_code == 200
        body2 = resp2.json()
        assert_payment_status(body2, "AUTHORIZED")

    async def test_idemp_009_concurrent_submissions_produce_exactly_1_payment(
        self, api_client, payment_payload, configure_mock
    ):
        """IDEMP-009: 10 concurrent submissions with same key → exactly 1 payment.

        This is the race condition test. Without proper locking, concurrent
        requests with the same idempotency key could each create a payment
        before any has a chance to store the key.
        """
        await configure_mock(scenario="normal", idempotency_enabled=True)

        key = "idemp-009-concurrent"
        payload = payment_payload(idempotency_key=key)

        # Fire 10 concurrent requests
        async def submit():
            async with httpx.AsyncClient(
                base_url=str(api_client.base_url), timeout=httpx.Timeout(10.0)
            ) as c:
                return await c.post("/v1/payments", json=payload)

        responses = await asyncio.gather(*[submit() for _ in range(10)])

        # All should succeed (200 or cached)
        successful = [r for r in responses if r.status_code == 200]
        assert len(successful) == 10, (
            f"Expected all 10 to return 200, got statuses: "
            f"{[r.status_code for r in responses]}"
        )

        # All should reference the same payment
        payment_ids = {r.json()["id"] for r in successful}
        assert len(payment_ids) == 1, (
            f"DOUBLE CHARGE: {len(payment_ids)} distinct payments created from "
            f"10 concurrent requests with same key. IDs: {payment_ids}"
        )


@pytest.mark.p1
@pytest.mark.idempotency
class TestIdempotencyEdgeCases:
    """P1/P2 tests for idempotency edge cases."""

    async def test_idemp_004_missing_key_generates_server_side_key(
        self, api_client, payment_payload
    ):
        """IDEMP-004: Missing idempotency key → server generates one."""
        payload = payment_payload()
        payload.pop("idempotency_key", None)

        resp = await api_client.post("/v1/payments", json=payload)
        assert resp.status_code == 200

        body = resp.json()
        assert body.get("idempotency_key"), "Server should generate an idempotency key"
        assert_payment_status(body, "AUTHORIZED")

    @pytest.mark.p2
    async def test_idemp_005_malformed_keys_rejected(self, api_client, payment_payload):
        """IDEMP-005: Empty and oversized keys → 400 Bad Request."""
        # Empty key
        payload = payment_payload(idempotency_key="")
        resp = await api_client.post("/v1/payments", json=payload)
        assert resp.status_code == 400

        # Key too long (>256 chars)
        payload = payment_payload(idempotency_key="x" * 257)
        resp = await api_client.post("/v1/payments", json=payload)
        assert resp.status_code == 400

    async def test_idemp_006_expired_key_allows_new_payment(
        self, api_client, configure_mock, payment_payload
    ):
        """IDEMP-006: Expired key → new payment created."""
        await configure_mock(
            scenario="normal", idempotency_enabled=True, idempotency_ttl_seconds=1
        )

        key = "idemp-006-expiry"
        payload = payment_payload(idempotency_key=key)

        resp1 = await api_client.post("/v1/payments", json=payload)
        assert resp1.status_code == 200
        id1 = resp1.json()["id"]

        # Wait for key to expire
        await asyncio.sleep(2)

        resp2 = await api_client.post("/v1/payments", json=payload)
        assert resp2.status_code == 200
        id2 = resp2.json()["id"]

        assert id1 != id2, "After TTL expiry, a new payment should be created"

    async def test_idemp_007_key_reuse_after_decline_returns_cached_decline(
        self, api_client, configure_mock, payment_payload
    ):
        """IDEMP-007: Key reuse after DECLINED → returns cached decline."""
        key = "idemp-007-decline"

        # Configure to decline
        await configure_mock(
            scenario="normal",
            idempotency_enabled=True,
            force_status="DECLINED",
            decline_code="INSUFFICIENT_FUNDS",
        )

        payload = payment_payload(idempotency_key=key)
        resp1 = await api_client.post("/v1/payments", json=payload)
        assert resp1.status_code == 200
        assert resp1.json()["status"] == "DECLINED"

        # Reconfigure to normal (should not matter — cached)
        await configure_mock(scenario="normal", idempotency_enabled=True)

        resp2 = await api_client.post("/v1/payments", json=payload)
        assert resp2.status_code == 200
        assert resp2.json()["status"] == "DECLINED", "Should return cached decline"
        assert resp2.json()["id"] == resp1.json()["id"]

    @pytest.mark.p2
    async def test_idemp_010_same_key_different_accounts_independent(
        self, api_client, configure_mock, payment_payload
    ):
        """IDEMP-010: Same key across different accounts → independent payments."""
        await configure_mock(scenario="normal", idempotency_enabled=True)

        key = "idemp-010-cross-account"

        payload1 = payment_payload(idempotency_key=key, account_id="acct_001")
        payload2 = payment_payload(idempotency_key=key, account_id="acct_002")

        resp1 = await api_client.post("/v1/payments", json=payload1)
        resp2 = await api_client.post("/v1/payments", json=payload2)

        assert resp1.status_code == 200
        assert resp2.status_code == 200

        id1 = resp1.json()["id"]
        id2 = resp2.json()["id"]

        assert id1 != id2, (
            "Same idempotency key on different accounts should create separate payments"
        )
