"""Polling helpers for async webhook arrival."""

from __future__ import annotations

import time

import httpx


def wait_for_webhooks(
    receiver_url: str,
    idempotency_key: str,
    timeout: float = 5.0,
    expected_count: int = 1,
    poll_interval: float = 0.1,
) -> list[dict]:
    """Poll the webhook receiver until expected webhooks arrive or timeout.

    Returns all matching webhooks found (may be fewer than expected_count
    if the timeout is reached).
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            resp = httpx.get(
                f"{receiver_url}/webhooks",
                params={"idempotency_key": idempotency_key},
                timeout=2.0,
            )
            webhooks = resp.json()
            if len(webhooks) >= expected_count:
                return webhooks
        except (httpx.ConnectError, httpx.TimeoutException):
            pass
        time.sleep(poll_interval)

    # Return whatever we have at timeout
    try:
        resp = httpx.get(
            f"{receiver_url}/webhooks",
            params={"idempotency_key": idempotency_key},
            timeout=2.0,
        )
        return resp.json()
    except Exception:
        return []


def wait_for_webhook_count(
    receiver_url: str,
    expected_count: int,
    timeout: float = 5.0,
    poll_interval: float = 0.1,
) -> int:
    """Poll until the total webhook count reaches the expected value."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            resp = httpx.get(f"{receiver_url}/webhooks/count", timeout=2.0)
            count = resp.json().get("count", 0)
            if count >= expected_count:
                return count
        except (httpx.ConnectError, httpx.TimeoutException):
            pass
        time.sleep(poll_interval)

    try:
        resp = httpx.get(f"{receiver_url}/webhooks/count", timeout=2.0)
        return resp.json().get("count", 0)
    except Exception:
        return 0
