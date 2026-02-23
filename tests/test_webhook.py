"""Webhook Delivery Tests (6 tests).

Category 3: Tests that verify webhook delivery behavior, ensuring merchants
receive exactly one notification per payment event, even during retries.
"""

import asyncio

import httpx
import pytest

from tests.helpers.assertions import (
    assert_payment_status,
    assert_webhook_count,
    assert_webhook_payload,
)


@pytest.mark.p0
@pytest.mark.webhook
class TestWebhookCritical:
    """P0 webhook tests that catch the double-charge incident side effects."""

    async def test_hook_001_exactly_one_webhook_despite_retries(
        self, api_client, configure_mock, webhook_capture, payment_payload
    ):
        """HOOK-001: Exactly 1 webhook per payment despite retries.

        When a payment times out and is retried, the merchant should receive
        exactly one webhook notification, not one per attempt.
        """
        key = "hook-001-single-webhook"

        await configure_mock(
            scenario="response_lost",
            delay_ms=5000,
            idempotency_enabled=True,
            webhook_url=webhook_capture.url,
            webhook_delay_ms=100,
        )

        payload = payment_payload(idempotency_key=key)

        # First attempt — times out on client
        short_client = httpx.AsyncClient(
            base_url=str(api_client.base_url), timeout=httpx.Timeout(1.5)
        )
        try:
            with pytest.raises(httpx.ReadTimeout):
                await short_client.post("/v1/payments", json=payload)
        finally:
            await short_client.aclose()

        await asyncio.sleep(2)

        # Retry (normal mode, same key)
        await configure_mock(
            scenario="normal",
            idempotency_enabled=True,
            webhook_url=webhook_capture.url,
            webhook_delay_ms=100,
        )
        resp = await api_client.post("/v1/payments", json=payload)
        assert resp.status_code == 200

        # Wait for webhooks
        await webhook_capture.wait_for_webhook(timeout=5, count=1)

        # Should be exactly 1 webhook
        assert_webhook_count(webhook_capture.payloads, 1)
        assert_webhook_payload(webhook_capture.payloads[0], "AUTHORIZED")

    async def test_hook_005_no_webhook_for_idempotent_cache_hit(
        self, api_client, configure_mock, webhook_capture, payment_payload
    ):
        """HOOK-005: No webhook for idempotent cache hits.

        When a duplicate request hits the idempotency cache, no new webhook
        should be emitted. Only the original payment creation triggers a webhook.
        """
        key = "hook-005-no-dup-webhook"

        await configure_mock(
            scenario="normal",
            idempotency_enabled=True,
            webhook_url=webhook_capture.url,
            webhook_delay_ms=100,
        )

        payload = payment_payload(idempotency_key=key)

        # First submission — triggers webhook
        resp1 = await api_client.post("/v1/payments", json=payload)
        assert resp1.status_code == 200

        # Second submission — cache hit, no new webhook
        resp2 = await api_client.post("/v1/payments", json=payload)
        assert resp2.status_code == 200

        # Wait a reasonable time for any webhooks
        await asyncio.sleep(3)

        assert_webhook_count(webhook_capture.payloads, 1)


@pytest.mark.p1
@pytest.mark.webhook
class TestWebhookBehavior:
    """P1 webhook tests for delivery correctness and ordering."""

    async def test_hook_002_webhook_payload_accuracy(
        self, api_client, configure_mock, webhook_capture, payment_payload
    ):
        """HOOK-002: Webhook payload contains correct payment details."""
        await configure_mock(
            scenario="normal",
            webhook_url=webhook_capture.url,
            webhook_delay_ms=100,
        )

        payload = payment_payload(amount="250.50", currency="EUR")
        resp = await api_client.post("/v1/payments", json=payload)
        assert resp.status_code == 200
        payment_id = resp.json()["id"]

        # Wait for webhook
        await webhook_capture.wait_for_webhook(timeout=5, count=1)
        assert webhook_capture.webhook_count >= 1

        webhook = webhook_capture.payloads[0]
        assert webhook["payment_id"] == payment_id
        assert webhook["amount"] == "250.50"
        assert webhook["currency"] == "EUR"
        assert webhook["status"] == "AUTHORIZED"

    async def test_hook_003_webhook_logical_ordering(
        self, api_client, configure_mock, webhook_capture, payment_payload
    ):
        """HOOK-003: Webhooks arrive in logical order (AUTHORIZED before CAPTURED)."""
        await configure_mock(
            scenario="normal",
            webhook_url=webhook_capture.url,
            webhook_delay_ms=100,
        )

        payload = payment_payload()
        resp = await api_client.post("/v1/payments", json=payload)
        assert resp.status_code == 200
        payment_id = resp.json()["id"]

        # Wait for AUTHORIZED webhook
        await webhook_capture.wait_for_webhook(timeout=5, count=1)

        # Now capture the payment
        capture_resp = await api_client.post(
            f"/v1/payments/{payment_id}/capture",
            json={"amount": "100.00", "currency": "USD"},
        )
        assert capture_resp.status_code == 200

        # Wait for CAPTURED webhook
        await webhook_capture.wait_for_webhook(timeout=5, count=2)

        # Verify ordering
        statuses = [w["status"] for w in webhook_capture.payloads]
        assert statuses[0] == "AUTHORIZED", f"First webhook should be AUTHORIZED, got {statuses}"
        assert statuses[1] in ("CAPTURED", "REFUNDED"), f"Second webhook unexpected: {statuses}"

    async def test_hook_004_webhook_retries_on_endpoint_failure(
        self, api_client, configure_mock, webhook_capture, payment_payload
    ):
        """HOOK-004: Webhook retries when endpoint returns errors."""
        # Configure capture server to fail first 2 times
        webhook_capture.configure_failures(2)

        await configure_mock(
            scenario="normal",
            webhook_url=webhook_capture.url,
            webhook_delay_ms=100,
        )

        payload = payment_payload()
        resp = await api_client.post("/v1/payments", json=payload)
        assert resp.status_code == 200

        # Wait for webhook to eventually be delivered after retries
        await webhook_capture.wait_for_webhook(timeout=15, count=1)

        assert webhook_capture.webhook_count >= 1
        assert_webhook_payload(webhook_capture.payloads[0], "AUTHORIZED")

    async def test_hook_006_webhook_for_late_resolved_timeout(
        self, api_client, configure_mock, webhook_capture, payment_payload
    ):
        """HOOK-006: Webhook delivered for late-resolved timeout payment.

        Even when the HTTP response is lost, the webhook should still be
        delivered to the merchant for the authorized payment.
        """
        key = "hook-006-late-webhook"

        await configure_mock(
            scenario="response_lost",
            delay_ms=5000,
            idempotency_enabled=True,
            webhook_url=webhook_capture.url,
            webhook_delay_ms=500,
        )

        payload = payment_payload(idempotency_key=key)

        # Submit and timeout
        short_client = httpx.AsyncClient(
            base_url=str(api_client.base_url), timeout=httpx.Timeout(1.5)
        )
        try:
            with pytest.raises(httpx.ReadTimeout):
                await short_client.post("/v1/payments", json=payload)
        finally:
            await short_client.aclose()

        # Wait for server-side processing + webhook delivery
        webhooks = await webhook_capture.wait_for_webhook(timeout=10, count=1)

        assert len(webhooks) >= 1
        assert_webhook_payload(webhooks[0].payload, "AUTHORIZED")
