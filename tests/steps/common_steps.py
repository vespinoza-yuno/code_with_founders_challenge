"""Common Behave step definitions shared across all feature files.

Provides the background steps for mock server setup, configuration,
and shared assertions used by multiple test categories.
"""

import sys
from pathlib import Path

import httpx
from behave import given, then, when

from tests.helpers.async_runner import run_async  # noqa: F401 — re-exported for compat

# Ensure src is importable
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))


def before_all(context: Context):
    """Start mock server before all tests."""
    from mock_server.app import create_app

    app = create_app()
    config = uvicorn.Config(app, host=MOCK_HOST, port=MOCK_PORT, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    context.mock_server = server
    context.mock_host = MOCK_HOST
    context.mock_port = MOCK_PORT
    context.base_url = f"http://{MOCK_HOST}:{MOCK_PORT}"

    # Wait for server to start
    async def wait_for_server():
        async with httpx.AsyncClient() as client:
            for _ in range(50):
                try:
                    resp = await client.post(f"{context.base_url}/v1/mock/reset")
                    if resp.status_code == 200:
                        return
                except httpx.ConnectError:
                    pass
                await asyncio.sleep(0.1)
            raise RuntimeError("Mock server failed to start")

    run_async(wait_for_server())


def after_scenario(context: Context, scenario):
    """Reset mock server state after each scenario."""
    async def reset():
        async with httpx.AsyncClient() as client:
            await client.post(f"{context.base_url}/v1/mock/reset")

    run_async(reset())


# ---------------------------------------------------------------------------
# Background / Given steps
# ---------------------------------------------------------------------------


@given("a clean mock server state")
def step_clean_state(context):
    """Reset the mock server to a clean state."""
    async def reset():
        async with httpx.AsyncClient() as client:
            resp = await client.post(f"{context.base_url}/v1/mock/reset")
            assert resp.status_code == 200

    run_async(reset())
    context.payments = {}
    context.responses = []
    context.webhook_payloads = []


@given("the mock server is running")
def step_server_running(context):
    """Verify the mock server is accessible."""
    async def check():
        async with httpx.AsyncClient() as client:
            resp = await client.get(f"{context.base_url}/v1/mock/requests/count")
            assert resp.status_code == 200

    run_async(check())


@given('the mock server is configured for "{scenario}" with timeout {timeout_ms:d}ms')
def step_configure_scenario_timeout(context, scenario, timeout_ms):
    """Configure mock server with a specific scenario and timeout."""
    async def configure():
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                f"{context.base_url}/v1/mock/configure",
                json={
                    "scenario": scenario,
                    "delay_ms": timeout_ms,
                    "idempotency_enabled": True,
                },
            )
            assert resp.status_code == 200

    run_async(configure())


@given('the mock server is configured for "{scenario}" with fail_count {count:d}')
def step_configure_scenario_fail_count(context, scenario, count):
    """Configure mock server with fail count."""
    async def configure():
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                f"{context.base_url}/v1/mock/configure",
                json={
                    "scenario": scenario,
                    "fail_count": count,
                    "idempotency_enabled": True,
                },
            )
            assert resp.status_code == 200

    run_async(configure())


@given("idempotency enforcement is enabled")
def step_idempotency_enabled(context):
    """Enable idempotency enforcement on the mock server."""
    async def configure():
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                f"{context.base_url}/v1/mock/configure",
                json={"idempotency_enabled": True},
            )
            assert resp.status_code == 200

    run_async(configure())


@given("state transition validation is enabled")
def step_state_validation_enabled(context):
    """Enable state transition validation."""
    async def configure():
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                f"{context.base_url}/v1/mock/configure",
                json={"state_transition_validation": True},
            )
            assert resp.status_code == 200

    run_async(configure())


@given('the mock server is reconfigured for "{scenario}" mode')
@when('the mock server is reconfigured for "{scenario}" mode')
def step_reconfigure(context, scenario):
    """Reconfigure mock server to a different scenario."""
    async def configure():
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                f"{context.base_url}/v1/mock/configure",
                json={
                    "scenario": scenario,
                    "idempotency_enabled": True,
                },
            )
            assert resp.status_code == 200

    run_async(configure())


# ---------------------------------------------------------------------------
# Common assertions
# ---------------------------------------------------------------------------


@then("no double-charge should occur")
def step_no_double_charge(context):
    """Assert that no double-charge occurred across all responses."""
    payment_ids = set()
    for resp_data in context.responses:
        if isinstance(resp_data, dict) and resp_data.get("id"):
            payment_ids.add(resp_data["id"])

    assert len(payment_ids) <= 1, (
        f"DOUBLE CHARGE DETECTED! Found {len(payment_ids)} distinct "
        f"payment IDs: {payment_ids}"
    )


@then("exactly {count:d} payment(s) should exist in the system")
def step_exact_payment_count(context, count):
    """Assert the exact number of payments in the system."""
    payment_ids = set()
    for resp_data in context.responses:
        if isinstance(resp_data, dict) and resp_data.get("id"):
            payment_ids.add(resp_data["id"])

    assert len(payment_ids) == count, (
        f"Expected {count} payment(s), found {len(payment_ids)}: {payment_ids}"
    )


@then("exactly {count:d} payment should exist in the system")
def step_exact_single_payment(context, count):
    """Assert the exact number of payments in the system (singular form)."""
    step_exact_payment_count(context, count)


@then("exactly {count:d} payment should be authorized")
def step_exact_authorized_count(context, count):
    """Assert exactly N payments with AUTHORIZED status."""
    step_exact_authorized_payment_count(context, count)


@then("exactly {count:d} authorized payment should exist")
def step_exact_authorized_payment_count(context, count):
    """Assert exactly N payments with AUTHORIZED status."""
    authorized = set()
    for resp_data in context.responses:
        if isinstance(resp_data, dict) and resp_data.get("status") == "AUTHORIZED":
            authorized.add(resp_data["id"])

    assert len(authorized) == count, (
        f"Expected {count} AUTHORIZED payment(s), found {len(authorized)}"
    )
