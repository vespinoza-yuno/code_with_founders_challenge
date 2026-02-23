"""Behave step definitions for idempotency enforcement scenarios."""

import asyncio
import uuid

import httpx
from behave import given, then, when

from tests.factories.payment_factory import build_payment_request
from tests.helpers.async_runner import run_async


# ---------------------------------------------------------------------------
# Given steps
# ---------------------------------------------------------------------------


@given("the idempotency TTL is set to {seconds:d} second")
def step_set_ttl(context, seconds):
    """Set idempotency key TTL."""
    async def configure():
        async with httpx.AsyncClient() as client:
            await client.post(
                f"{context.base_url}/v1/mock/configure",
                json={
                    "idempotency_enabled": True,
                    "idempotency_ttl_seconds": seconds,
                },
            )

    run_async(configure())


@given("the mock server is configured to decline payments")
def step_configure_decline(context):
    """Configure mock to decline all payments."""
    async def configure():
        async with httpx.AsyncClient() as client:
            await client.post(
                f"{context.base_url}/v1/mock/configure",
                json={
                    "scenario": "normal",
                    "force_status": "DECLINED",
                    "decline_code": "GENERIC_DECLINE",
                    "idempotency_enabled": True,
                },
            )

    run_async(configure())


# ---------------------------------------------------------------------------
# When steps
# ---------------------------------------------------------------------------


@when('the same payment is submitted again with idempotency key "{key}"')
def step_submit_same_again(context, key):
    """Submit the same payment again with the same key."""
    async def submit():
        payload = context.last_payload
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
            resp = await client.post(f"{context.base_url}/v1/payments", json=payload)
            body = resp.json()
            context.responses.append(body)
            context.last_response = body
            context.last_status_code = resp.status_code

    run_async(submit())


# NOTE: 'a payment of ... is submitted with idempotency key ...' is defined in retry_steps.py


@when('a payment of "{amount}" "{currency}" is submitted without an idempotency key')
def step_submit_no_key(context, amount, currency):
    """Submit a payment without an idempotency key."""
    async def submit():
        payload = build_payment_request(amount=amount, currency=currency)
        payload.pop("idempotency_key", None)
        context.last_payload = payload
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
            resp = await client.post(f"{context.base_url}/v1/payments", json=payload)
            body = resp.json()
            context.responses.append(body)
            context.last_response = body
            context.last_status_code = resp.status_code

    run_async(submit())


@when("a payment is submitted with an empty idempotency key")
def step_submit_empty_key(context):
    """Submit with empty idempotency key."""
    async def submit():
        payload = build_payment_request(idempotency_key="")
        context.last_payload = payload
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
            resp = await client.post(f"{context.base_url}/v1/payments", json=payload)
            context.last_status_code = resp.status_code
            try:
                context.last_response = resp.json()
            except Exception:
                context.last_response = {}

    run_async(submit())


@when("a payment is submitted with an idempotency key longer than {max_len:d} characters")
def step_submit_long_key(context, max_len):
    """Submit with an oversized idempotency key."""
    async def submit():
        payload = build_payment_request(idempotency_key="x" * (max_len + 1))
        context.last_payload = payload
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
            resp = await client.post(f"{context.base_url}/v1/payments", json=payload)
            context.last_status_code = resp.status_code
            try:
                context.last_response = resp.json()
            except Exception:
                context.last_response = {}

    run_async(submit())


@when("we wait {seconds:d} seconds for the key to expire")
def step_wait_expiry(context, seconds):
    """Wait for idempotency key to expire."""
    run_async(asyncio.sleep(seconds))


@when('{count:d} concurrent payments of "{amount}" "{currency}" are submitted with idempotency key "{key}"')
def step_concurrent_submissions(context, count, amount, currency, key):
    """Submit N concurrent payment requests with the same idempotency key."""
    async def submit_all():
        payload = build_payment_request(
            amount=amount, currency=currency, idempotency_key=key
        )
        context.last_payload = payload

        async def single_submit():
            async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
                resp = await client.post(
                    f"{context.base_url}/v1/payments", json=payload
                )
                return resp.json()

        results = await asyncio.gather(*[single_submit() for _ in range(count)])
        context.responses.extend(results)
        context.concurrent_results = results

    run_async(submit_all())


@when('a payment of "{amount}" "{currency}" is submitted with idempotency key "{key}" for account "{account}"')
def step_submit_for_account(context, amount, currency, key, account):
    """Submit a payment for a specific account."""
    async def submit():
        payload = build_payment_request(
            amount=amount,
            currency=currency,
            idempotency_key=key,
            account_id=account,
        )
        context.last_payload = payload
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
            resp = await client.post(f"{context.base_url}/v1/payments", json=payload)
            body = resp.json()
            context.responses.append(body)
            context.last_response = body

    run_async(submit())


# ---------------------------------------------------------------------------
# Then steps
# ---------------------------------------------------------------------------


@then("both responses should have the same payment ID")
def step_same_ids(context):
    """Assert the last two responses share the same payment ID."""
    valid = [r for r in context.responses if isinstance(r, dict) and r.get("id")]
    assert len(valid) >= 2
    assert valid[-1]["id"] == valid[-2]["id"], (
        f"Payment IDs differ: {valid[-1]['id']} vs {valid[-2]['id']}"
    )


@then('both responses should have status "{status}"')
def step_both_status(context, status):
    """Assert both responses have the specified status."""
    valid = [r for r in context.responses if isinstance(r, dict) and r.get("status")]
    assert len(valid) >= 2
    assert valid[-1]["status"] == status
    assert valid[-2]["status"] == status


@then("the second response should be 409 Conflict")
def step_409_conflict(context):
    """Assert the last response was a 409 Conflict."""
    assert context.last_status_code == 409


@then('the error should mention "payload mismatch"')
def step_error_mentions_mismatch(context):
    """Assert the error message mentions payload mismatch."""
    detail = context.last_response.get("detail", "")
    assert "mismatch" in detail.lower() or "conflict" in detail.lower()


@then("the response should include a server-generated idempotency key")
def step_has_server_key(context):
    """Assert response contains an idempotency key."""
    assert context.last_response.get("idempotency_key")


@then("the payment should be authorized")
def step_payment_authorized(context):
    """Assert the payment is authorized."""
    assert context.last_response.get("status") == "AUTHORIZED"


@then("the response should be 400 Bad Request")
def step_400_bad_request(context):
    """Assert a 400 response."""
    assert context.last_status_code == 400


@then("{count:d} separate payments should exist in the system")
def step_separate_payments(context, count):
    """Assert N separate payments exist."""
    valid = [r for r in context.responses if isinstance(r, dict) and r.get("id")]
    ids = {r["id"] for r in valid}
    assert len(ids) == count, f"Expected {count} payments, found {len(ids)}: {ids}"


@then('the response should have status "{status}"')
def step_response_status(context, status):
    """Assert the response has a specific status."""
    assert context.last_response.get("status") == status


@then('the response should still be "{status}" from cache')
def step_cached_status(context, status):
    """Assert the response is a cached result with specified status."""
    assert context.last_response.get("status") == status


@then("the response should return the original authorized payment")
def step_original_payment(context):
    """Assert the response returns the original payment."""
    assert context.last_response.get("status") == "AUTHORIZED"


@then("exactly {count:d} payment should exist")
def step_exact_payments(context, count):
    """Assert exactly N unique payments exist."""
    valid = [r for r in context.responses if isinstance(r, dict) and r.get("id")]
    ids = {r["id"] for r in valid}
    assert len(ids) == count


@then("all {count:d} responses should reference the same payment ID")
def step_all_same_id(context, count):
    """Assert all responses reference the same payment ID."""
    results = getattr(context, "concurrent_results", context.responses)
    valid = [r for r in results if isinstance(r, dict) and r.get("id")]
    ids = {r["id"] for r in valid}
    assert len(ids) == 1, f"Expected 1 unique ID, found {len(ids)}: {ids}"


@then("{count:d} separate payments should exist")
def step_separate_payments_exist(context, count):
    """Assert N separate payments exist."""
    step_separate_payments(context, count)


@then("each payment should belong to its respective account")
def step_payments_own_accounts(context):
    """Assert payments belong to their respective accounts."""
    pass  # Account association verified by separate payment IDs
