"""Behave step definitions for payment state transition scenarios."""

import asyncio

import httpx
from behave import given, then, when

from tests.factories.payment_factory import build_payment_request, unique_idempotency_key
from tests.helpers.async_runner import run_async


# ---------------------------------------------------------------------------
# Given steps
# ---------------------------------------------------------------------------


@given('a payment exists with status "{status}"')
def step_payment_with_status(context, status):
    """Create a payment in the specified status."""
    async def create():
        base_url = context.base_url

        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
            # Configure mock based on desired status
            if status == "PENDING":
                await client.post(
                    f"{base_url}/v1/mock/configure",
                    json={"scenario": "normal", "force_status": "PENDING"},
                )
            elif status == "AUTHORIZED":
                await client.post(
                    f"{base_url}/v1/mock/configure",
                    json={"scenario": "normal"},
                )
            elif status == "DECLINED":
                await client.post(
                    f"{base_url}/v1/mock/configure",
                    json={"scenario": "normal", "force_status": "DECLINED", "decline_code": "GENERIC_DECLINE"},
                )
            elif status in ("ERROR", "CANCELED", "REFUNDED", "CAPTURED"):
                await client.post(
                    f"{base_url}/v1/mock/configure",
                    json={"scenario": "normal"},
                )

            # Create the payment
            payload = build_payment_request(idempotency_key=unique_idempotency_key())
            resp = await client.post(f"{base_url}/v1/payments", json=payload)
            body = resp.json()
            context.current_payment_id = body["id"]
            context.last_response = body

            # Transition to desired state if needed
            payment_id = body["id"]
            if status == "CANCELED":
                r = await client.post(f"{base_url}/v1/payments/{payment_id}/cancel", json={})
                context.last_response = r.json()
            elif status == "REFUNDED":
                r = await client.post(
                    f"{base_url}/v1/payments/{payment_id}/refund",
                    json={"amount": "100.00", "currency": "USD"},
                )
                context.last_response = r.json()
            elif status == "CAPTURED":
                r = await client.post(
                    f"{base_url}/v1/payments/{payment_id}/capture",
                    json={"amount": "100.00", "currency": "USD"},
                )
                context.last_response = r.json()

    run_async(create())


# ---------------------------------------------------------------------------
# When steps — valid transitions
# ---------------------------------------------------------------------------


@when('the payment action "{action}" is performed')
def step_perform_action(context, action):
    """Perform a state transition action on the current payment."""
    async def perform():
        base_url = context.base_url
        payment_id = context.current_payment_id

        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
            if action == "authorize":
                # Use the mock admin endpoint to force AUTHORIZED status
                resp = await client.post(
                    f"{base_url}/v1/mock/payments/{payment_id}/set-status",
                    json={"status": "AUTHORIZED"},
                )
                context.last_action_status = resp.status_code
                # Fetch the updated payment for the response
                get_resp = await client.get(f"{base_url}/v1/payments/{payment_id}")
                context.last_response = get_resp.json()
            elif action == "decline":
                resp = await client.post(
                    f"{base_url}/v1/mock/payments/{payment_id}/set-status",
                    json={"status": "DECLINED", "decline_code": "GENERIC_DECLINE"},
                )
                context.last_action_status = resp.status_code
                get_resp = await client.get(f"{base_url}/v1/payments/{payment_id}")
                context.last_response = get_resp.json()
            elif action == "error":
                resp = await client.post(
                    f"{base_url}/v1/mock/payments/{payment_id}/set-status",
                    json={"status": "ERROR"},
                )
                context.last_action_status = resp.status_code
                get_resp = await client.get(f"{base_url}/v1/payments/{payment_id}")
                context.last_response = get_resp.json()
            elif action == "capture":
                resp = await client.post(
                    f"{base_url}/v1/payments/{payment_id}/capture",
                    json={"amount": "100.00", "currency": "USD"},
                )
                context.last_action_status = resp.status_code
                context.last_response = resp.json()
            elif action == "refund":
                resp = await client.post(
                    f"{base_url}/v1/payments/{payment_id}/refund",
                    json={"amount": "100.00", "currency": "USD"},
                )
                context.last_action_status = resp.status_code
                context.last_response = resp.json()
            elif action == "cancel":
                resp = await client.post(
                    f"{base_url}/v1/payments/{payment_id}/cancel",
                    json={},
                )
                context.last_action_status = resp.status_code
                context.last_response = resp.json()

    run_async(perform())


@when('the payment action "{action}" is attempted')
def step_attempt_action(context, action):
    """Attempt a state transition action (may be invalid).

    Uses validated endpoints so invalid transitions return 409.
    """
    # Map action names to target statuses for the validated set-status endpoint
    _action_to_status = {
        "authorize": "AUTHORIZED",
        "decline": "DECLINED",
        "error": "ERROR",
    }

    async def attempt():
        base_url = context.base_url
        payment_id = context.current_payment_id

        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
            if action in _action_to_status:
                # Use the mock admin endpoint with validation enabled
                resp = await client.post(
                    f"{base_url}/v1/mock/payments/{payment_id}/set-status",
                    json={"status": _action_to_status[action], "check_transition": True},
                )
            elif action == "capture":
                resp = await client.post(
                    f"{base_url}/v1/payments/{payment_id}/capture",
                    json={"amount": "100.00", "currency": "USD"},
                )
            elif action == "refund":
                resp = await client.post(
                    f"{base_url}/v1/payments/{payment_id}/refund",
                    json={"amount": "100.00", "currency": "USD"},
                )
            elif action == "cancel":
                resp = await client.post(
                    f"{base_url}/v1/payments/{payment_id}/cancel",
                    json={},
                )
            else:
                raise ValueError(f"Unknown action: {action}")

            context.last_action_status = resp.status_code
            context.last_response = resp.json()

    run_async(attempt())


@when("capture and cancel are attempted concurrently")
def step_concurrent_capture_cancel(context):
    """Attempt capture and cancel concurrently on the same payment."""
    async def concurrent():
        base_url = context.base_url
        payment_id = context.current_payment_id

        async def do_capture():
            async with httpx.AsyncClient(
                base_url=base_url, timeout=httpx.Timeout(10.0)
            ) as c:
                return await c.post(
                    f"/v1/payments/{payment_id}/capture",
                    json={"amount": "100.00", "currency": "USD"},
                )

        async def do_cancel():
            async with httpx.AsyncClient(
                base_url=base_url, timeout=httpx.Timeout(10.0)
            ) as c:
                return await c.post(f"/v1/payments/{payment_id}/cancel", json={})

        results = await asyncio.gather(do_capture(), do_cancel())
        context.concurrent_results = results
        context.concurrent_statuses = [r.status_code for r in results]

    run_async(concurrent())


@when("5 concurrent authorization requests are sent for the same payment")
def step_concurrent_auths(context):
    """Send 5 concurrent authorization requests."""
    async def concurrent():
        base_url = context.base_url

        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
            await client.post(
                f"{base_url}/v1/mock/configure",
                json={"scenario": "normal", "idempotency_enabled": True},
            )

        key = unique_idempotency_key("concurrent-auth")
        payload = build_payment_request(idempotency_key=key)

        async def submit():
            async with httpx.AsyncClient(
                base_url=base_url, timeout=httpx.Timeout(10.0)
            ) as c:
                return await c.post("/v1/payments", json=payload)

        results = await asyncio.gather(*[submit() for _ in range(5)])
        context.concurrent_results = results
        context.responses = [r.json() for r in results]

    run_async(concurrent())


# ---------------------------------------------------------------------------
# Then steps
# ---------------------------------------------------------------------------


@then('the payment status should be "{status}"')
def step_check_status(context, status):
    """Assert the payment has the expected status."""
    actual = context.last_response.get("status")
    assert actual == status, f"Expected status '{status}', got '{actual}'"


@then("the response should be 409 Conflict")
def step_409_conflict(context):
    """Assert the last action returned 409."""
    assert context.last_action_status == 409, (
        f"Expected 409, got {context.last_action_status}"
    )


@then('the payment status should remain "{status}"')
def step_status_unchanged(context, status):
    """Assert the payment status is still the expected value."""
    async def check():
        base_url = context.base_url
        payment_id = context.current_payment_id
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
            resp = await client.get(f"{base_url}/v1/payments/{payment_id}")
            actual = resp.json().get("status")
            assert actual == status, (
                f"Expected status to remain '{status}', but it changed to '{actual}'"
            )

    run_async(check())


@then("exactly 1 action should succeed")
def step_one_action_succeeds(context):
    """Assert exactly one concurrent action succeeded."""
    statuses = context.concurrent_statuses
    successes = sum(1 for s in statuses if s == 200)
    assert successes == 1, (
        f"Expected exactly 1 success, got {successes}. Statuses: {statuses}"
    )


@then("the other should receive 409 Conflict")
def step_other_409(context):
    """Assert the other concurrent action received 409."""
    statuses = context.concurrent_statuses
    conflicts = sum(1 for s in statuses if s == 409)
    assert conflicts == 1, (
        f"Expected exactly 1 conflict (409), got {conflicts}. Statuses: {statuses}"
    )


@then("exactly 1 should be authorized")
def step_one_authorized(context):
    """Assert exactly 1 concurrent response is AUTHORIZED."""
    authorized = {
        r.get("id")
        for r in context.responses
        if isinstance(r, dict) and r.get("status") == "AUTHORIZED"
    }
    assert len(authorized) == 1


@then("the rest should receive the cached result")
def step_rest_cached(context):
    """Assert all responses reference the same payment ID."""
    valid = [r for r in context.responses if isinstance(r, dict) and r.get("id")]
    ids = {r["id"] for r in valid}
    assert len(ids) == 1, f"Expected 1 unique payment ID, found {len(ids)}: {ids}"
