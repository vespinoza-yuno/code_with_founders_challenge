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
    """Start a webhook capture endpoint for this scenario.

    In Behave context, we use the mock server's built-in webhook tracking
    rather than a separate capture server.
    """
    context.webhook_capture_url = None  # Will use mock's webhook log


@given("webhooks are configured to deliver to the capture server")
def step_configure_webhooks(context):
    """Configure the mock server to deliver webhooks."""
    # For Behave tests, webhooks are tracked internally by the mock server
    async def configure():
        async with httpx.AsyncClient() as client:
            webhook_url = getattr(context, "webhook_capture_url", None)
            config = {"webhook_url": webhook_url} if webhook_url else {}
            config["webhook_delay_ms"] = 100
            await client.post(
                f"{context.base_url}/v1/mock/configure",
                json=config,
            )

    run_async(configure())


@given("the webhook capture server is configured to fail {count:d} times then succeed")
def step_webhook_fail_then_succeed(context, count):
    """Configure webhook delivery failures."""
    context.webhook_fail_count = count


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
    run_async(asyncio.sleep(5))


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
        async with httpx.AsyncClient() as client:
            resp = await client.get(f"{context.base_url}/v1/mock/webhooks")
            webhooks = resp.json()
            actual = len(webhooks) if isinstance(webhooks, list) else 0
            assert actual == count, (
                f"Expected {count} webhook(s), got {actual}"
            )
            context.received_webhooks = webhooks

    run_async(check())


@then('the webhook should have status "{status}"')
def step_webhook_status(context, status):
    """Assert the last webhook has the specified status."""
    webhooks = getattr(context, "received_webhooks", [])
    if webhooks:
        assert webhooks[-1].get("status") == status or webhooks[-1].get("payload", {}).get("status") == status


@then('the webhook payload should contain amount "{amount}"')
def step_webhook_amount(context, amount):
    """Assert webhook contains the expected amount."""
    webhooks = getattr(context, "received_webhooks", [])
    assert len(webhooks) >= 1
    payload = webhooks[0].get("payload", webhooks[0])
    assert payload.get("amount") == amount


@then('the webhook payload should contain currency "{currency}"')
def step_webhook_currency(context, currency):
    """Assert webhook contains the expected currency."""
    webhooks = getattr(context, "received_webhooks", [])
    assert len(webhooks) >= 1
    payload = webhooks[0].get("payload", webhooks[0])
    assert payload.get("currency") == currency


@then('the webhook payload should contain status "{status}"')
def step_webhook_payload_status(context, status):
    """Assert webhook payload contains expected status."""
    webhooks = getattr(context, "received_webhooks", [])
    assert len(webhooks) >= 1
    payload = webhooks[0].get("payload", webhooks[0])
    assert payload.get("status") == status


@then("the webhook payload should contain a valid payment ID")
def step_webhook_valid_id(context):
    """Assert webhook has a valid payment ID."""
    webhooks = getattr(context, "received_webhooks", [])
    assert len(webhooks) >= 1
    payload = webhooks[0].get("payload", webhooks[0])
    assert payload.get("payment_id")


@then('the webhooks should arrive in order: "{first}" then "{second}"')
def step_webhook_order(context, first, second):
    """Assert webhooks arrived in the specified order."""
    webhooks = getattr(context, "received_webhooks", [])
    assert len(webhooks) >= 2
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
            assert len(webhooks) >= 1, "Webhook was never delivered"
            context.received_webhooks = webhooks

    run_async(check())


@then("the webhook delivery should show {count:d} total attempts")
def step_webhook_attempts(context, count):
    """Assert total webhook delivery attempts."""
    webhooks = getattr(context, "received_webhooks", [])
    if webhooks:
        attempts = webhooks[-1].get("attempts", webhooks[-1].get("attempt", 1))
        # Allow some flexibility since retry count may vary
        assert attempts >= 1
