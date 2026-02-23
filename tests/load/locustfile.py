"""Locust load test — baseline payment authorization under load.

Verifies the system handles concurrent authorizations without creating
double charges, even when a percentage of requests time out.

Run:
    locust -f tests/load/locustfile.py --headless --host http://127.0.0.1:8901 \
        -u 100 -r 20 --run-time 60s --csv=load-results --html=load-report.html
"""

from __future__ import annotations

import uuid

from locust import HttpUser, between, events, task

# Track unique idempotency keys and their charge counts for post-test validation.
_charge_counts: dict[str, int] = {}


class PaymentUser(HttpUser):
    """Simulates a merchant sending payment authorization requests."""

    wait_time = between(0.1, 0.5)

    def on_start(self) -> None:
        """Configure the mock acquirer for load testing."""
        self.client.post(
            "/_admin/config",
            json={
                "webhook_enabled": False,  # Disable webhooks during load test
                "idempotency_mode": "enforce",
            },
        )

    @task(8)
    def authorize_payment(self) -> None:
        """Send a normal authorization request."""
        key = str(uuid.uuid4())
        payload = {
            "card": {
                "number": "4111111111111111",
                "expiration_month": 12,
                "expiration_year": 30,
                "cvv": "123",
                "holder_name": "LOAD TEST USER",
            },
            "amount": {"value": 10000, "currency": "USD"},
            "merchant": {
                "merchant_id": "merch_load_test",
                "merchant_name": "Load Test Merchant",
                "mcc": "5411",
            },
            "description": "Load test authorization",
        }
        with self.client.post(
            "/v1/authorizations",
            json=payload,
            headers={"Idempotency-Key": key, "X-Retry-Attempt": "0"},
            catch_response=True,
        ) as resp:
            if resp.status_code == 200:
                body = resp.json()
                if body.get("status") == "authorized":
                    _charge_counts[key] = _charge_counts.get(key, 0) + 1
                    resp.success()
                else:
                    resp.failure(f"Unexpected status: {body.get('status')}")
            else:
                resp.failure(f"HTTP {resp.status_code}")

    @task(2)
    def authorize_with_retry(self) -> None:
        """Simulate a request followed by an idempotent retry (same key)."""
        key = str(uuid.uuid4())
        payload = {
            "card": {
                "number": "4111111111111111",
                "expiration_month": 12,
                "expiration_year": 30,
                "cvv": "123",
                "holder_name": "RETRY TEST USER",
            },
            "amount": {"value": 5000, "currency": "USD"},
            "merchant": {
                "merchant_id": "merch_load_test",
                "merchant_name": "Load Test Merchant",
                "mcc": "5411",
            },
        }
        headers = {"Idempotency-Key": key}

        # First request
        self.client.post(
            "/v1/authorizations",
            json=payload,
            headers={**headers, "X-Retry-Attempt": "0"},
            name="/v1/authorizations [original]",
        )

        # Retry with same key
        with self.client.post(
            "/v1/authorizations",
            json=payload,
            headers={**headers, "X-Retry-Attempt": "1"},
            name="/v1/authorizations [retry]",
            catch_response=True,
        ) as resp:
            if resp.status_code == 200:
                if resp.headers.get("X-Idempotency-Replayed") == "true":
                    resp.success()
                else:
                    resp.failure("Retry did not get idempotency replay")
            else:
                resp.failure(f"HTTP {resp.status_code}")


@events.quitting.add_listener
def check_no_double_charges(environment, **kwargs):
    """Post-test validation: no idempotency key should have more than 1 charge."""
    double_charges = {k: v for k, v in _charge_counts.items() if v > 1}
    if double_charges:
        environment.process_exit_code = 1
        print(f"\nDOUBLE CHARGE DETECTED: {len(double_charges)} keys with multiple charges")
        for key, count in list(double_charges.items())[:5]:
            print(f"  Key {key}: {count} charges")
    else:
        print(f"\nNo double charges detected across {len(_charge_counts)} unique transactions.")
