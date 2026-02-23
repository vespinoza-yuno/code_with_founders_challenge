"""Convenience wrapper around httpx for direct API testing against the mock acquirer."""

from __future__ import annotations

import uuid
from typing import Any

import httpx

from src.contracts.authorization import AuthorizationRequest


class PaymentAPIClient:
    """Thin HTTP client for the mock acquirer — used when testing the API
    directly (bypassing the gateway's retry logic)."""

    def __init__(self, base_url: str, timeout: float = 10.0):
        self.base_url = base_url
        self.timeout = timeout
        self._client = httpx.Client(base_url=base_url, timeout=timeout)

    # -- Authorization requests ------------------------------------------------

    def authorize(
        self,
        request: AuthorizationRequest,
        idempotency_key: str | None = None,
        timeout: float | None = None,
        retry_attempt: int = 0,
    ) -> httpx.Response:
        """Send an authorization request. Returns the raw httpx.Response."""
        headers: dict[str, str] = {
            "X-Retry-Attempt": str(retry_attempt),
        }
        if idempotency_key is not None:
            headers["Idempotency-Key"] = idempotency_key
        else:
            headers["Idempotency-Key"] = str(uuid.uuid4())

        return self._client.post(
            "/v1/authorizations",
            json=request.model_dump(),
            headers=headers,
            timeout=timeout or self.timeout,
        )

    def authorize_raw(
        self,
        json_body: dict[str, Any],
        idempotency_key: str | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        """Send a raw JSON body (useful for malformed-request tests)."""
        headers: dict[str, str] = {}
        if idempotency_key is not None:
            headers["Idempotency-Key"] = idempotency_key
        if extra_headers:
            headers.update(extra_headers)
        return self._client.post(
            "/v1/authorizations",
            json=json_body,
            headers=headers,
        )

    # -- Admin / introspection -------------------------------------------------

    def configure_acquirer(self, **kwargs: Any) -> httpx.Response:
        """Update the mock acquirer behavior at runtime."""
        return self._client.post("/_admin/config", json=kwargs)

    def reset(self) -> httpx.Response:
        """Clear all mock acquirer state and reset behavior to defaults."""
        return self._client.post("/_admin/reset")

    def get_transactions(self) -> list[dict[str, Any]]:
        """Inspect the internal transaction ledger."""
        resp = self._client.get("/_admin/transactions")
        resp.raise_for_status()
        return resp.json()

    def get_transactions_for_key(self, idempotency_key: str) -> list[dict[str, Any]]:
        """Get transactions filtered by idempotency key."""
        resp = self._client.get(f"/_admin/transactions/{idempotency_key}")
        if resp.status_code == 404:
            return []
        resp.raise_for_status()
        return resp.json()

    def get_idempotency_keys(self) -> list[dict[str, Any]]:
        """Inspect stored idempotency entries."""
        resp = self._client.get("/_admin/idempotency-keys")
        resp.raise_for_status()
        return resp.json()

    # -- Lifecycle -------------------------------------------------------------

    def close(self) -> None:
        self._client.close()
