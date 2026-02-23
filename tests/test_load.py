"""Load & Performance Tests (4 tests, stretch goal).

Category 5: Concurrency and load tests that verify the system behaves
correctly under high throughput. These tests use higher concurrency levels
and longer durations than the unit tests.
"""

import asyncio

import httpx
import pytest

from tests.factories.payment_factory import build_payment_request, unique_idempotency_key


@pytest.mark.load
@pytest.mark.slow
class TestLoadConcurrency:
    """Stretch goal: load and concurrency stress tests."""

    @pytest.mark.timeout(60)
    async def test_load_001_concurrent_payments_no_phantom_duplicates(
        self, api_client, configure_mock
    ):
        """LOAD-001: 100 concurrent payments with unique keys → exactly 100 authorizations.

        Each payment has a unique idempotency key, so all should succeed independently.
        No phantom duplicates should appear.
        """
        await configure_mock(scenario="normal", idempotency_enabled=True)

        count = 100
        payloads = [
            build_payment_request(
                amount="10.00",
                currency="USD",
                idempotency_key=unique_idempotency_key(f"load-001-{i}"),
            )
            for i in range(count)
        ]

        async def submit(payload):
            async with httpx.AsyncClient(
                base_url=str(api_client.base_url), timeout=httpx.Timeout(30.0)
            ) as c:
                return await c.post("/v1/payments", json=payload)

        responses = await asyncio.gather(*[submit(p) for p in payloads])

        successful = [r for r in responses if r.status_code == 200]
        assert len(successful) == count, (
            f"Expected {count} successful payments, got {len(successful)}. "
            f"Failures: {[(r.status_code, r.text[:100]) for r in responses if r.status_code != 200]}"
        )

        payment_ids = {r.json()["id"] for r in successful}
        assert len(payment_ids) == count, (
            f"Expected {count} unique payment IDs, got {len(payment_ids)}. "
            "Some payments were incorrectly deduplicated."
        )

    @pytest.mark.timeout(30)
    async def test_load_002_concurrent_same_key_exactly_one(
        self, api_client, configure_mock
    ):
        """LOAD-002: 50 threads same idempotency key → exactly 1 authorization.

        Hammers the idempotency lock with 50 concurrent requests using the same key.
        Only 1 payment should be created.
        """
        await configure_mock(scenario="normal", idempotency_enabled=True)

        key = unique_idempotency_key("load-002")
        payload = build_payment_request(
            amount="50.00", currency="USD", idempotency_key=key
        )

        count = 50

        async def submit():
            async with httpx.AsyncClient(
                base_url=str(api_client.base_url), timeout=httpx.Timeout(30.0)
            ) as c:
                return await c.post("/v1/payments", json=payload)

        responses = await asyncio.gather(*[submit() for _ in range(count)])

        successful = [r for r in responses if r.status_code == 200]
        assert len(successful) == count, f"All should get 200, got: {[r.status_code for r in responses]}"

        payment_ids = {r.json()["id"] for r in successful}
        assert len(payment_ids) == 1, (
            f"CRITICAL: {len(payment_ids)} payments created from {count} concurrent "
            f"requests with same key. Expected exactly 1. IDs: {payment_ids}"
        )

    @pytest.mark.timeout(60)
    async def test_load_003_sustained_timeout_rate_no_cascade(
        self, api_client, configure_mock
    ):
        """LOAD-003: 20% timeout rate over 50 requests → no cascade failure.

        Simulates intermittent timeouts. Payments with unique keys should each
        eventually succeed or fail individually without cascading.
        """
        await configure_mock(
            scenario="intermittent",
            fail_count=1,  # Every other request fails once
            idempotency_enabled=True,
        )

        total = 50
        payloads = [
            build_payment_request(
                amount="25.00",
                currency="USD",
                idempotency_key=unique_idempotency_key(f"load-003-{i}"),
            )
            for i in range(total)
        ]

        async def submit_with_retry(payload):
            """Submit with simple manual retry."""
            async with httpx.AsyncClient(
                base_url=str(api_client.base_url), timeout=httpx.Timeout(10.0)
            ) as c:
                for attempt in range(3):
                    try:
                        resp = await c.post("/v1/payments", json=payload)
                        if resp.status_code == 200:
                            return resp
                        if resp.status_code == 500:
                            await asyncio.sleep(0.1 * (attempt + 1))
                            continue
                        return resp
                    except httpx.TimeoutException:
                        await asyncio.sleep(0.1 * (attempt + 1))
                return None

        responses = await asyncio.gather(*[submit_with_retry(p) for p in payloads])

        successful = [r for r in responses if r is not None and r.status_code == 200]
        # At least 80% should succeed after retries
        success_rate = len(successful) / total
        assert success_rate >= 0.8, (
            f"Success rate {success_rate:.0%} below 80% threshold. "
            f"Cascade failure detected: {len(successful)}/{total} succeeded."
        )

    @pytest.mark.timeout(30)
    async def test_load_004_idempotency_store_consistency_under_load(
        self, api_client, configure_mock
    ):
        """LOAD-004: Idempotency store remains consistent under concurrent load.

        Mix of same-key and different-key requests submitted concurrently.
        Verifies that the idempotency store correctly differentiates between
        payments that should be deduplicated vs. created independently.
        """
        await configure_mock(scenario="normal", idempotency_enabled=True)

        # 5 groups of 10 concurrent requests, each group shares a key
        groups = 5
        per_group = 10

        all_tasks = []
        group_keys = []

        for g in range(groups):
            key = unique_idempotency_key(f"load-004-group-{g}")
            group_keys.append(key)
            payload = build_payment_request(
                amount=f"{(g + 1) * 10}.00",
                currency="USD",
                idempotency_key=key,
            )
            for _ in range(per_group):

                async def submit(p=payload):
                    async with httpx.AsyncClient(
                        base_url=str(api_client.base_url), timeout=httpx.Timeout(30.0)
                    ) as c:
                        return await c.post("/v1/payments", json=p)

                all_tasks.append(submit())

        responses = await asyncio.gather(*all_tasks)

        # Should have exactly `groups` unique payment IDs
        successful = [r for r in responses if r.status_code == 200]
        payment_ids = {r.json()["id"] for r in successful}

        assert len(payment_ids) == groups, (
            f"Expected {groups} unique payments (one per group), "
            f"got {len(payment_ids)}. Idempotency store inconsistency."
        )
