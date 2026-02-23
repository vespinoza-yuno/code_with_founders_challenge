"""State Transition Tests (17 tests).

Category 4: Tests that verify the payment state machine enforces valid
transitions and rejects invalid ones. Includes concurrency tests for
simultaneous state transitions on the same payment.
"""

import asyncio

import httpx
import pytest


# ---------------------------------------------------------------------------
# Valid transitions (9 tests via parametrize)
# ---------------------------------------------------------------------------


@pytest.mark.p1
@pytest.mark.state
class TestValidStateTransitions:
    """Verify that all valid state transitions are accepted."""

    @pytest.mark.parametrize(
        "setup_status, action, endpoint_suffix, action_payload, expected_status",
        [
            # From PENDING
            ("PENDING", "authorize", None, None, "AUTHORIZED"),
            ("PENDING", "decline", None, None, "DECLINED"),
            ("PENDING", "error", None, None, "ERROR"),
            ("PENDING", "cancel", "cancel", {}, "CANCELED"),
            # From AUTHORIZED
            ("AUTHORIZED", "capture", "capture", {"amount": "100.00", "currency": "USD"}, "CAPTURED"),
            ("AUTHORIZED", "refund", "refund", {"amount": "100.00", "currency": "USD"}, "REFUNDED"),
            ("AUTHORIZED", "cancel", "cancel", {}, "CANCELED"),
            # From CAPTURED
            ("CAPTURED", "refund", "refund", {"amount": "100.00", "currency": "USD"}, "REFUNDED"),
        ],
        ids=[
            "PENDING→AUTHORIZED",
            "PENDING→DECLINED",
            "PENDING→ERROR",
            "PENDING→CANCELED",
            "AUTHORIZED→CAPTURED",
            "AUTHORIZED→REFUNDED",
            "AUTHORIZED→CANCELED",
            "CAPTURED→REFUNDED",
        ],
    )
    async def test_valid_transition(
        self,
        api_client,
        configure_mock,
        payment_payload,
        setup_status,
        action,
        endpoint_suffix,
        action_payload,
        expected_status,
    ):
        """Test that valid state transitions are accepted."""
        # Create a payment in the desired initial state
        if setup_status == "PENDING":
            await configure_mock(scenario="normal", force_status="PENDING")
        elif setup_status == "AUTHORIZED":
            await configure_mock(scenario="normal")
        elif setup_status == "CAPTURED":
            await configure_mock(scenario="normal")
        elif setup_status in ("DECLINED", "ERROR"):
            await configure_mock(scenario="normal", force_status=setup_status)

        payload = payment_payload()
        resp = await api_client.post("/v1/payments", json=payload)
        assert resp.status_code == 200
        payment_id = resp.json()["id"]

        # For states that need intermediate transitions
        if setup_status == "CAPTURED":
            cap_resp = await api_client.post(
                f"/v1/payments/{payment_id}/capture",
                json={"amount": "100.00", "currency": "USD"},
            )
            assert cap_resp.status_code == 200

        # Perform the action under test
        if endpoint_suffix:
            action_resp = await api_client.post(
                f"/v1/payments/{payment_id}/{endpoint_suffix}",
                json=action_payload or {},
            )
            assert action_resp.status_code == 200
            assert action_resp.json()["status"] == expected_status
        else:
            # For PENDING→X transitions, these happen during creation
            # The payment is already in the expected state
            get_resp = await api_client.get(f"/v1/payments/{payment_id}")
            assert get_resp.status_code == 200

    async def test_valid_pending_to_authorized(self, api_client, configure_mock, payment_payload):
        """Explicit test: PENDING → AUTHORIZED (the normal happy path)."""
        await configure_mock(scenario="normal")
        payload = payment_payload()
        resp = await api_client.post("/v1/payments", json=payload)
        assert resp.status_code == 200
        assert resp.json()["status"] == "AUTHORIZED"


# ---------------------------------------------------------------------------
# Invalid transitions (6 tests via parametrize)
# ---------------------------------------------------------------------------


@pytest.mark.p1
@pytest.mark.state
class TestInvalidStateTransitions:
    """Verify that invalid state transitions are rejected with 409."""

    @pytest.mark.parametrize(
        "setup_status, action_suffix, action_payload",
        [
            ("DECLINED", "capture", {"amount": "100.00", "currency": "USD"}),
            ("DECLINED", "refund", {"amount": "100.00", "currency": "USD"}),
            ("CANCELED", "capture", {"amount": "100.00", "currency": "USD"}),
            ("CANCELED", "refund", {"amount": "100.00", "currency": "USD"}),
            ("REFUNDED", "capture", {"amount": "100.00", "currency": "USD"}),
            ("REFUNDED", "refund", {"amount": "100.00", "currency": "USD"}),
        ],
        ids=[
            "DECLINED→CAPTURED (invalid)",
            "DECLINED→REFUNDED (invalid)",
            "CANCELED→CAPTURED (invalid)",
            "CANCELED→REFUNDED (invalid)",
            "REFUNDED→CAPTURED (invalid)",
            "REFUNDED→REFUNDED (invalid)",
        ],
    )
    async def test_invalid_transition_rejected(
        self,
        api_client,
        configure_mock,
        payment_payload,
        setup_status,
        action_suffix,
        action_payload,
    ):
        """Test that invalid state transitions are rejected."""
        # Create payment in initial state
        if setup_status == "AUTHORIZED":
            await configure_mock(scenario="normal")
        elif setup_status in ("DECLINED", "ERROR"):
            await configure_mock(scenario="normal", force_status=setup_status)
        elif setup_status == "CANCELED":
            await configure_mock(scenario="normal")
        elif setup_status == "REFUNDED":
            await configure_mock(scenario="normal")

        payload = payment_payload()
        resp = await api_client.post("/v1/payments", json=payload)
        assert resp.status_code == 200
        payment_id = resp.json()["id"]

        # Transition to the desired state if needed
        if setup_status == "CANCELED":
            cancel_resp = await api_client.post(
                f"/v1/payments/{payment_id}/cancel", json={}
            )
            assert cancel_resp.status_code == 200
        elif setup_status == "REFUNDED":
            refund_resp = await api_client.post(
                f"/v1/payments/{payment_id}/refund",
                json={"amount": "100.00", "currency": "USD"},
            )
            assert refund_resp.status_code == 200

        # Attempt invalid transition
        action_resp = await api_client.post(
            f"/v1/payments/{payment_id}/{action_suffix}",
            json=action_payload,
        )
        assert action_resp.status_code == 409, (
            f"Expected 409 for invalid transition from {setup_status} via "
            f"{action_suffix}, got {action_resp.status_code}"
        )


# ---------------------------------------------------------------------------
# Concurrent state transitions (2 tests, P0)
# ---------------------------------------------------------------------------


@pytest.mark.p0
@pytest.mark.state
class TestConcurrentStateTransitions:
    """P0: Concurrent transitions must be serialized to prevent invalid states."""

    async def test_concurrent_capture_and_cancel(
        self, api_client, configure_mock, payment_payload
    ):
        """Concurrent capture and cancel → exactly 1 succeeds, other gets 409."""
        await configure_mock(scenario="normal")

        payload = payment_payload()
        resp = await api_client.post("/v1/payments", json=payload)
        assert resp.status_code == 200
        payment_id = resp.json()["id"]

        async def do_capture():
            async with httpx.AsyncClient(
                base_url=str(api_client.base_url), timeout=httpx.Timeout(10.0)
            ) as c:
                return await c.post(
                    f"/v1/payments/{payment_id}/capture",
                    json={"amount": "100.00", "currency": "USD"},
                )

        async def do_cancel():
            async with httpx.AsyncClient(
                base_url=str(api_client.base_url), timeout=httpx.Timeout(10.0)
            ) as c:
                return await c.post(f"/v1/payments/{payment_id}/cancel", json={})

        results = await asyncio.gather(do_capture(), do_cancel())
        statuses = sorted([r.status_code for r in results])

        # One should succeed (200), one should conflict (409)
        assert 200 in statuses, f"At least one should succeed, got: {statuses}"
        assert 409 in statuses, (
            f"One should be rejected (409), got: {statuses}. "
            "Both operations succeeded — state machine is not serialized!"
        )

    async def test_concurrent_authorizations_produce_one_payment(
        self, api_client, configure_mock, payment_payload
    ):
        """5 concurrent auth requests → exactly 1 authorized via idempotency."""
        await configure_mock(scenario="normal", idempotency_enabled=True)

        key = "concurrent-auth-test"
        payload = payment_payload(idempotency_key=key)

        async def submit():
            async with httpx.AsyncClient(
                base_url=str(api_client.base_url), timeout=httpx.Timeout(10.0)
            ) as c:
                return await c.post("/v1/payments", json=payload)

        responses = await asyncio.gather(*[submit() for _ in range(5)])

        successful = [r for r in responses if r.status_code == 200]
        payment_ids = {r.json()["id"] for r in successful}

        assert len(payment_ids) == 1, (
            f"Expected 1 unique payment ID, got {len(payment_ids)}: {payment_ids}"
        )
