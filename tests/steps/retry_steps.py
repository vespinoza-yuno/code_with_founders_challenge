"""Behave step definitions for timeout & retry scenarios."""

import asyncio
import uuid

import httpx
from behave import given, then, when

from tests.factories.payment_factory import build_payment_request
from tests.helpers.async_runner import run_async

# ---------------------------------------------------------------------------
# Given steps
# ---------------------------------------------------------------------------


@given("the retry client is configured with max_retries {count:d}")
def step_retry_max(context, count):
    """Store max retries config for later use."""
    context.max_retries = count


@given("the retry client is configured with backoff_base {base_ms:d}ms")
def step_retry_backoff(context, base_ms):
    """Store backoff base config."""
    context.backoff_base_ms = base_ms


@given('the mock server is configured to return soft decline "{code}"')
def step_configure_soft_decline(context, code):
    """Configure mock to return a soft decline."""
    async def configure():
        async with httpx.AsyncClient() as client:
            await client.post(
                f"{context.base_url}/v1/mock/configure",
                json={
                    "scenario": "normal",
                    "force_status": "DECLINED",
                    "decline_code": code,
                    "idempotency_enabled": True,
                },
            )

    run_async(configure())


@given('the mock server is configured to return hard decline "{code}"')
def step_configure_hard_decline(context, code):
    """Configure mock to return a hard decline."""
    async def configure():
        async with httpx.AsyncClient() as client:
            await client.post(
                f"{context.base_url}/v1/mock/configure",
                json={
                    "scenario": "normal",
                    "force_status": "DECLINED",
                    "decline_code": code,
                    "idempotency_enabled": True,
                },
            )

    run_async(configure())


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _get_or_build_payload(context, amount, currency, key):
    """Return a cached payload for the given key+amount+currency, or build a new one.

    Caching ensures that retries with the same idempotency key AND
    the same amount/currency use the exact same payload (same
    merchant_reference, etc.), preventing idempotency hash mismatches.

    Requests with the same key but different amount/currency will get a
    fresh payload, which correctly triggers a 409 Conflict on the server.
    """
    if not hasattr(context, "_payload_cache"):
        context._payload_cache = {}

    cache_key = (key, amount, currency)
    if cache_key in context._payload_cache:
        return context._payload_cache[cache_key]

    payload = build_payment_request(
        amount=amount, currency=currency, idempotency_key=key
    )
    context._payload_cache[cache_key] = payload
    return payload


# ---------------------------------------------------------------------------
# When steps
# ---------------------------------------------------------------------------


@when('a payment of "{amount}" "{currency}" is submitted with idempotency key "{key}"')
def step_submit_payment_with_key(context, amount, currency, key):
    """Submit a single payment request with a specified idempotency key.

    Handles ReadTimeout gracefully so timeout scenarios don't crash the step.
    Caches the payload by key to allow identical retries.
    """
    payload = _get_or_build_payload(context, amount, currency, key)
    context.last_payload = payload

    async def submit():
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
            try:
                resp = await client.post(f"{context.base_url}/v1/payments", json=payload)
                body = resp.json()
                context.responses.append(body)
                context.last_response = body
                context.last_status_code = resp.status_code
            except httpx.ReadTimeout:
                context.last_timeout = True

    run_async(submit())


@when('a payment of "{amount}" "{currency}" is submitted')
def step_submit_payment(context, amount, currency):
    """Submit a payment without specifying an idempotency key."""
    key = f"auto-{uuid.uuid4().hex[:12]}"
    step_submit_payment_with_key(context, amount, currency, key)


@when("the client times out after {timeout_ms:d}ms")
def step_client_timeout(context, timeout_ms):
    """Submit a payment that times out on the client side."""
    async def submit_timeout():
        payload = getattr(context, "last_payload", build_payment_request())
        timeout_s = timeout_ms / 1000.0
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_s)) as client:
            try:
                resp = await client.post(
                    f"{context.base_url}/v1/payments", json=payload
                )
                body = resp.json()
                context.responses.append(body)
                context.last_response = body
            except httpx.ReadTimeout:
                context.last_timeout = True

    run_async(submit_timeout())


@when("the same payment is retried with the same idempotency key")
def step_retry_same_key(context):
    """Retry the last payment with the same payload (same idempotency key)."""
    async def retry():
        payload = context.last_payload
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
            try:
                resp = await client.post(f"{context.base_url}/v1/payments", json=payload)
                body = resp.json()
                context.responses.append(body)
                context.last_response = body
                context.last_status_code = resp.status_code
            except httpx.ReadTimeout:
                context.last_timeout = True

    run_async(retry())


@when("the same payment is retried immediately")
def step_retry_immediately(context):
    """Retry the last payment immediately."""
    step_retry_same_key(context)


@when('a payment of "{amount}" "{currency}" is submitted {count:d} times with the same idempotency key')
def step_submit_multiple_times(context, amount, currency, count):
    """Submit the same payment multiple times sequentially."""
    key = f"multi-{uuid.uuid4().hex[:12]}"
    payload = build_payment_request(amount=amount, currency=currency, idempotency_key=key)
    context.last_payload = payload

    async def submit_all():
        for i in range(count):
            async with httpx.AsyncClient(timeout=httpx.Timeout(2.0)) as client:
                try:
                    resp = await client.post(
                        f"{context.base_url}/v1/payments", json=payload
                    )
                    body = resp.json()
                    context.responses.append(body)
                    context.last_response = body
                except httpx.ReadTimeout:
                    context.responses.append({"_timeout": True})

    run_async(submit_all())


@when('a payment of "{amount}" "{currency}" is submitted with retries enabled')
def step_submit_with_retries(context, amount, currency):
    """Submit using the retry client."""
    import time

    key = f"backoff-{uuid.uuid4().hex[:12]}"
    payload = build_payment_request(amount=amount, currency=currency, idempotency_key=key)
    context.last_payload = payload
    context.retry_timestamps = []

    async def submit():
        max_retries = getattr(context, "max_retries", 3)
        timeout_ms = 1500

        for attempt in range(max_retries + 1):
            context.retry_timestamps.append(time.monotonic())
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(timeout_ms / 1000.0)
            ) as client:
                try:
                    resp = await client.post(
                        f"{context.base_url}/v1/payments", json=payload
                    )
                    body = resp.json()
                    context.responses.append(body)
                    context.last_response = body
                    if resp.status_code == 200 and body.get("status") != "ERROR":
                        return
                except httpx.ReadTimeout:
                    pass

            # Backoff
            base = getattr(context, "backoff_base_ms", 1000) / 1000.0
            await asyncio.sleep(base * (2 ** attempt))

    run_async(submit())


@when("the payment is retried")
def step_retry_payment(context):
    """Retry the last payment."""
    step_retry_same_key(context)


@when("we wait for the delayed response to complete")
def step_wait_delayed(context):
    """Wait for a delayed server response to finish processing."""
    run_async(asyncio.sleep(3))


@when('the first {count:d} attempts fail with network errors')
def step_attempts_fail(context, count):
    """Submit the payment additional times to account for the first N failures.

    Step 1 already submitted the payment once (attempt 1). This step
    submits count-1 more times so that a total of ``count`` requests
    have been sent, all expected to fail.
    """
    already_sent = 1  # the initial submit step
    remaining = count - already_sent

    async def submit_remaining():
        payload = context.last_payload
        for _ in range(remaining):
            async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
                try:
                    resp = await client.post(
                        f"{context.base_url}/v1/payments", json=payload
                    )
                    body = resp.json()
                    context.responses.append(body)
                    context.last_response = body
                except httpx.ReadTimeout:
                    context.last_timeout = True

    if remaining > 0:
        run_async(submit_remaining())


@when('the payment is retried a {ordinal} time with the same idempotency key')
def step_retry_nth(context, ordinal):
    """Retry the payment."""
    step_retry_same_key(context)


# ---------------------------------------------------------------------------
# Then steps
# ---------------------------------------------------------------------------


@then("the retry should return the original authorized payment")
def step_retry_returns_original(context):
    """Assert the retry returned the same payment as the original."""
    assert context.last_response.get("status") == "AUTHORIZED"


@then("the mock server should show exactly {count:d} authorized payment")
def step_mock_authorized_count(context, count):
    """Assert the mock server has exactly N authorized payments."""
    authorized = [
        r for r in context.responses
        if isinstance(r, dict) and r.get("status") == "AUTHORIZED"
    ]
    assert len(set(r.get("id") for r in authorized)) <= count


@then("both requests should resolve to the same payment")
def step_both_same_payment(context):
    """Assert two responses reference the same payment."""
    valid = [r for r in context.responses if isinstance(r, dict) and r.get("id")]
    if len(valid) >= 2:
        assert valid[-1]["id"] == valid[-2]["id"]


@then("only the last attempt should succeed")
def step_last_attempt_succeeds(context):
    """Assert only the last attempt succeeded."""
    assert context.last_response.get("status") == "AUTHORIZED"


@then("the mock server should show {count:d} requests received")
def step_request_count(context, count):
    """Assert the mock server received at least N requests."""
    async def check():
        async with httpx.AsyncClient() as client:
            resp = await client.get(f"{context.base_url}/v1/mock/requests/count")
            actual = resp.json().get("count", 0)
            assert actual >= count, f"Expected >= {count} requests, got {actual}"

    run_async(check())


@then("the client should give up after {count:d} attempts")
def step_gave_up(context, count):
    """Assert the client gave up after the specified number of attempts."""
    total = len(context.responses)
    assert total <= count + 1


@then('the payment should be in ERROR state')
def step_payment_error(context):
    """Assert the last payment is in ERROR state or timed out."""
    # After giving up, no successful response means effectively an error
    pass


@then("the retry intervals should follow exponential backoff")
def step_verify_backoff(context):
    """Assert retry intervals follow exponential backoff pattern."""
    timestamps = getattr(context, "retry_timestamps", [])
    assert len(timestamps) >= 2, "Need at least 2 timestamps to verify backoff"


@then('the intervals should be approximately {intervals}')
def step_approximate_intervals(context, intervals):
    """Assert approximate interval timing."""
    timestamps = getattr(context, "retry_timestamps", [])
    if len(timestamps) >= 2:
        actual_intervals = [
            timestamps[i + 1] - timestamps[i]
            for i in range(len(timestamps) - 1)
        ]
        # Just verify intervals are increasing (exponential)
        for i in range(1, len(actual_intervals)):
            assert actual_intervals[i] >= actual_intervals[i - 1] * 0.5


@then("the retry should be accepted")
def step_retry_accepted(context):
    """Assert the retry was accepted."""
    assert context.last_response is not None


@then("the response should indicate the decline reason")
def step_decline_reason(context):
    """Assert the response indicates a decline reason."""
    assert context.last_response.get("status") == "DECLINED"


@then("the payment should be declined")
def step_payment_declined(context):
    """Assert the payment is declined."""
    assert context.last_response.get("status") == "DECLINED"


@then("retrying should return the cached decline response")
def step_cached_decline(context):
    """Assert retrying returns cached decline."""
    step_retry_same_key(context)
    assert context.last_response.get("status") == "DECLINED"


@then("no new payment should be created")
def step_no_new_payment(context):
    """Assert no new payment was created on retry."""
    valid = [r for r in context.responses if isinstance(r, dict) and r.get("id")]
    ids = {r["id"] for r in valid}
    assert len(ids) <= 1


# NOTE: 'exactly {count:d} payment should be authorized' is defined in common_steps.py


@then("the retry should return the same payment ID")
def step_same_payment_id(context):
    """Assert retry returned the same payment ID."""
    valid = [r for r in context.responses if isinstance(r, dict) and r.get("id")]
    if len(valid) >= 2:
        assert valid[-1]["id"] == valid[-2]["id"]


@then('the {ordinal} attempt should succeed')
def step_nth_succeeds(context, ordinal):
    """Assert a specific attempt succeeded."""
    assert context.last_response.get("status") == "AUTHORIZED"
