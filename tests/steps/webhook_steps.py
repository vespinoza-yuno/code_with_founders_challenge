"""Behave step definitions for webhook delivery scenarios."""

import asyncio

import httpx
from behave import given, then, when

from tests.helpers.async_runner import run_async


# ---------------------------------------------------------------------------
# Given steps
# ---------------------------------------------------------------------------


@given("the webhook capture server is listening")
def step_webhook_listener(context):
    """Indicate that the mock server's built-in webhook sink is available.

    The webhook sink endpoint lives at /v1/mock/webhook-sink on the
    same mock server, so no separate server is needed.
    """
    context.webhook_capture_url = f"{context.base_url}/v1/mock/webhook-sink"


@given("webhooks are configured to deliver to the capture server")
def step_configure_webhooks(context):
    """Configure the mock server to deliver webhooks to the internal sink."""
    async def configure():
        webhook_url = getattr(context, "webhook_capture_url", None)
        if webhook_url is None:
            webhook_url = f"{context.base_url}/v1/mock/webhook-sink"
            context.webhook_capture_url = webhook_url

        async with httpx.AsyncClient() as client:
            await client.post(
                f"{context.base_url}/v1/mock/configure",
                json={
                    "webhook_url": webhook_url,
                    "webhook_delay_ms": 100,
                },
            )

    run_async(configure())


@given("the webhook capture server is configured to fail {count:d} times then succeed")
def step_webhook_fail_then_succeed(context, count):
    """Configure the webhook sink to fail the first N delivery attempts."""
    async def configure():
        async with httpx.AsyncClient() as client:
            await client.post(
                f"{context.base_url}/v1/mock/configure",
                json={"webhook_sink_fail_count": count},
            )

    run_async(configure())


# ---------------------------------------------------------------------------
# When steps
# ---------------------------------------------------------------------------


@when("we wait for the webhook to be delivered")
def step_wait_webhook(context):
    """Wait for webhook delivery."""
    run_async(asyncio.sleep(2))


@when("we wait for webhook delivery retries")
def step_wait_webhook_retries(context):
    """Wait for webhook delivery including retries."""
    run_async(asyncio.sleep(10))


@when("we wait for webhook delivery")
def step_wait_webhook_delivery(context):
    """Wait for any pending webhook deliveries."""
    run_async(asyncio.sleep(2))


@when("the payment is then captured")
def step_capture_payment(context):
    """Capture the last created payment."""
    async def capture():
        payment_id = context.last_response.get("id")
        assert payment_id, "No payment to capture"
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
            resp = await client.post(
                f"{context.base_url}/v1/payments/{payment_id}/capture",
                json={"amount": "100.00", "currency": "USD"},
            )
            assert resp.status_code == 200
            context.last_response = resp.json()
            context.responses.append(resp.json())

    run_async(capture())
    # Allow time for webhook delivery after capture
    run_async(asyncio.sleep(1))


@when("we wait for the payment to be processed internally")
def step_wait_internal_processing(context):
    """Wait for the server to finish internal processing."""
    run_async(asyncio.sleep(5))


# ---------------------------------------------------------------------------
# Then steps
# ---------------------------------------------------------------------------


@then("the webhook capture server should receive exactly {count:d} webhook")
def step_webhook_count(context, count):
    """Assert exact webhook count received."""
    async def check():
        # Give a moment for delivery to complete
        await asyncio.sleep(1)
        async with httpx.AsyncClient() as client:
            resp = await client.get(f"{context.base_url}/v1/mock/webhooks")
            webhooks = resp.json()
            actual = len(webhooks) if isinstance(webhooks, list) else 0
            assert actual == count, (
                f"Expected {count} webhook(s), got {actual}. Webhooks: {webhooks}"
            )
            context.received_webhooks = webhooks

    run_async(check())


@then('the webhook should have status "{status}"')
def step_webhook_status(context, status):
    """Assert the last webhook has the specified status."""
    webhooks = getattr(context, "received_webhooks", [])
    assert len(webhooks) >= 1, "No webhooks received"
    last = webhooks[-1]
    payload = last.get("payload", last)
    actual = payload.get("status")
    assert actual == status, f"Expected webhook status '{status}', got '{actual}'"


def _ensure_webhooks_fetched(context):
    """Fetch webhooks from mock server if not already fetched."""
    if getattr(context, "received_webhooks", None) is not None:
        return

    async def fetch():
        async with httpx.AsyncClient() as client:
            resp = await client.get(f"{context.base_url}/v1/mock/webhooks")
            context.received_webhooks = resp.json()

    run_async(fetch())


@then('the webhook payload should contain amount "{amount}"')
def step_webhook_amount(context, amount):
    """Assert webhook contains the expected amount."""
    _ensure_webhooks_fetched(context)
    webhooks = context.received_webhooks
    assert len(webhooks) >= 1, f"No webhooks received"
    payload = webhooks[0].get("payload", webhooks[0])
    assert payload.get("amount") == amount, (
        f"Expected amount '{amount}', got '{payload.get('amount')}'"
    )


@then('the webhook payload should contain currency "{currency}"')
def step_webhook_currency(context, currency):
    """Assert webhook contains the expected currency."""
    _ensure_webhooks_fetched(context)
    webhooks = context.received_webhooks
    assert len(webhooks) >= 1
    payload = webhooks[0].get("payload", webhooks[0])
    assert payload.get("currency") == currency, (
        f"Expected currency '{currency}', got '{payload.get('currency')}'"
    )


@then('the webhook payload should contain status "{status}"')
def step_webhook_payload_status(context, status):
    """Assert webhook payload contains expected status."""
    _ensure_webhooks_fetched(context)
    webhooks = context.received_webhooks
    assert len(webhooks) >= 1
    payload = webhooks[0].get("payload", webhooks[0])
    assert payload.get("status") == status


@then("the webhook payload should contain a valid payment ID")
def step_webhook_valid_id(context):
    """Assert webhook has a valid payment ID."""
    _ensure_webhooks_fetched(context)
    webhooks = context.received_webhooks
    assert len(webhooks) >= 1
    payload = webhooks[0].get("payload", webhooks[0])
    assert payload.get("payment_id")


@then('the webhooks should arrive in order: "{first}" then "{second}"')
def step_webhook_order(context, first, second):
    """Assert webhooks arrived in the specified order."""
    async def check():
        # Allow time for both webhooks to be delivered
        await asyncio.sleep(2)
        async with httpx.AsyncClient() as client:
            resp = await client.get(f"{context.base_url}/v1/mock/webhooks")
            webhooks = resp.json()
            context.received_webhooks = webhooks

    run_async(check())

    webhooks = context.received_webhooks
    assert len(webhooks) >= 2, f"Expected >= 2 webhooks, got {len(webhooks)}"
    statuses = []
    for w in webhooks:
        p = w.get("payload", w)
        statuses.append(p.get("status"))
    assert statuses[0] == first, f"First webhook: expected {first}, got {statuses[0]}"
    assert statuses[1] == second, f"Second webhook: expected {second}, got {statuses[1]}"


@then("the webhook should eventually be delivered")
def step_webhook_eventually_delivered(context):
    """Assert webhook was delivered after retries."""
    async def check():
        async with httpx.AsyncClient() as client:
            resp = await client.get(f"{context.base_url}/v1/mock/webhooks")
            webhooks = resp.json()
            delivered = [w for w in webhooks if w.get("delivered")]
            assert len(delivered) >= 1, "Webhook was never delivered"
            context.received_webhooks = webhooks

    run_async(check())


@then("the webhook delivery should show {count:d} total attempts")
def step_webhook_attempts(context, count):
    """Assert total webhook delivery attempts."""
    webhooks = getattr(context, "received_webhooks", [])
    assert len(webhooks) >= 1, "No webhooks found"
    attempts = webhooks[-1].get("attempts", 1)
    assert attempts == count, f"Expected {count} attempts, got {attempts}"
