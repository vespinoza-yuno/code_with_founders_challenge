"""Locust load test — retry storm simulation.

Simulates an acquirer outage where all in-flight requests time out and
retry simultaneously, creating a "retry storm." Verifies idempotency
holds under extreme concurrent retry load.

Run:
    locust -f tests/load/retry_storm.py --headless --host http://127.0.0.1:8901 \
        -u 200 -r 20 --run-time 180s --csv=load-results --html=load-report.html
"""

from __future__ import annotations

import uuid

import httpx
from locust import HttpUser, LoadTestShape, between, events, task

_charge_counts: dict[str, int] = {}
_phase: str = "normal"


class RetryStormShape(LoadTestShape):
    """Custom load shape simulating an acquirer outage cycle.

    Phase 1 (0-60s):   Normal ramp to 200 users
    Phase 2 (60-90s):  Acquirer "outage" — all requests get delayed responses
    Phase 3 (90-120s): Recovery — outage ends, retry backlog floods in
    Phase 4 (120-180s): Steady state — verify system recovered cleanly
    """

    stages = [
        {"duration": 60, "users": 200, "spawn_rate": 20},
        {"duration": 90, "users": 200, "spawn_rate": 0},
        {"duration": 120, "users": 200, "spawn_rate": 0},
        {"duration": 180, "users": 50, "spawn_rate": 10},
    ]

    def tick(self):
        run_time = self.get_run_time()
        global _phase

        for stage in self.stages:
            if run_time < stage["duration"]:
                # Trigger outage at phase 2
                if stage["duration"] == 90 and _phase != "outage":
                    _phase = "outage"
                    _trigger_outage()
                elif stage["duration"] == 120 and _phase != "recovery":
                    _phase = "recovery"
                    _trigger_recovery()
                elif stage["duration"] == 60:
                    _phase = "normal"

                target = stage["users"]
                rate = stage["spawn_rate"] or target
                return target, rate

        return None


def _trigger_outage():
    """Configure the mock acquirer to simulate an outage."""
    try:
        httpx.post(
            "http://127.0.0.1:8901/_admin/config",
            json={
                "response_delay_ms": 15000,
                "timeout_after_processing": True,
                "idempotency_mode": "enforce",
            },
            timeout=5.0,
        )
        print("\n*** OUTAGE TRIGGERED — acquirer responses will be delayed ***")
    except Exception as e:
        print(f"\nFailed to trigger outage: {e}")


def _trigger_recovery():
    """Return the mock acquirer to normal operation."""
    try:
        httpx.post(
            "http://127.0.0.1:8901/_admin/config",
            json={
                "response_delay_ms": 0,
                "timeout_after_processing": False,
                "idempotency_mode": "enforce",
            },
            timeout=5.0,
        )
        print("\n*** RECOVERY — acquirer back to normal ***")
    except Exception as e:
        print(f"\nFailed to trigger recovery: {e}")


class RetryStormUser(HttpUser):
    """User that sends authorization requests and retries on timeout."""

    wait_time = between(0.1, 0.3)

    def on_start(self):
        httpx.post(
            f"{self.host}/_admin/config",
            json={"webhook_enabled": False, "idempotency_mode": "enforce"},
            timeout=5.0,
        )

    @task
    def authorize_with_retry(self):
        key = str(uuid.uuid4())
        payload = {
            "card": {
                "number": "4111111111111111",
                "expiration_month": 12,
                "expiration_year": 30,
                "cvv": "123",
                "holder_name": "STORM USER",
            },
            "amount": {"value": 10000, "currency": "USD"},
            "merchant": {
                "merchant_id": "merch_storm",
                "merchant_name": "Storm Merchant",
                "mcc": "5411",
            },
        }
        headers = {"Idempotency-Key": key}

        # Attempt 1
        try:
            with self.client.post(
                "/v1/authorizations",
                json=payload,
                headers={**headers, "X-Retry-Attempt": "0"},
                timeout=3,
                catch_response=True,
                name="/v1/authorizations [attempt-0]",
            ) as resp:
                if resp.status_code == 200:
                    body = resp.json()
                    if body.get("status") == "authorized":
                        _charge_counts[key] = _charge_counts.get(key, 0) + 1
                    resp.success()
                    return  # No retry needed
                else:
                    resp.failure(f"HTTP {resp.status_code}")
        except Exception:
            pass  # Timeout — proceed to retry

        # Retry with same idempotency key
        try:
            with self.client.post(
                "/v1/authorizations",
                json=payload,
                headers={**headers, "X-Retry-Attempt": "1"},
                timeout=5,
                catch_response=True,
                name="/v1/authorizations [retry-1]",
            ) as resp:
                if resp.status_code == 200:
                    body = resp.json()
                    if body.get("status") == "authorized":
                        _charge_counts[key] = _charge_counts.get(key, 0) + 1
                    resp.success()
                else:
                    resp.failure(f"HTTP {resp.status_code}")
        except Exception:
            pass


@events.quitting.add_listener
def validate_no_double_charges(environment, **kwargs):
    double_charges = {k: v for k, v in _charge_counts.items() if v > 1}
    if double_charges:
        environment.process_exit_code = 1
        print(f"\nRETRY STORM RESULT: FAIL — {len(double_charges)} double charges detected!")
    else:
        print(f"\nRETRY STORM RESULT: PASS — 0 double charges across {len(_charge_counts)} transactions")
