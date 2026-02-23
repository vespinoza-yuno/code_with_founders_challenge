"""Payment gateway client with automatic retry logic.

This is the System Under Test (SUT). It wraps calls to the acquirer API
with configurable retry behavior and idempotency key management.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from src.contracts.authorization import AuthorizationRequest, AuthorizationResponse
from src.contracts.enums import HARD_DECLINE_REASONS

from .idempotency import generate_idempotency_key
from .retry_policy import RetryPolicy


@dataclass
class RetryAttempt:
    """Record of a single retry attempt."""

    attempt_number: int
    timestamp_ms: float
    http_status: int | None = None
    response_body: dict[str, Any] | None = None
    error: str | None = None
    timed_out: bool = False


@dataclass
class GatewayResult:
    """Complete result of a payment authorization attempt including retry history."""

    success: bool
    response: AuthorizationResponse | None = None
    http_status: int | None = None
    raw_response: dict[str, Any] | None = None
    idempotency_key: str = ""
    total_attempts: int = 0
    attempts: list[RetryAttempt] = field(default_factory=list)
    final_error: str | None = None
    was_idempotency_replay: bool = False
    elapsed_ms: float = 0.0


class PaymentGatewayClient:
    """Payment gateway client that calls the acquirer API with automatic retry logic.

    This is the component whose retry logic caused the double-charge incident.
    It sends authorization requests to the acquirer and retries on transient failures.
    """

    def __init__(
        self,
        acquirer_base_url: str,
        retry_policy: RetryPolicy | None = None,
        webhook_url: str | None = None,
    ):
        self.acquirer_base_url = acquirer_base_url
        self.retry_policy = retry_policy or RetryPolicy()
        self.webhook_url = webhook_url

    def authorize(
        self,
        request: AuthorizationRequest,
        idempotency_key: str | None = None,
    ) -> GatewayResult:
        """Send an authorization request with automatic retry on transient failures."""
        idem_key = idempotency_key or generate_idempotency_key()
        attempts: list[RetryAttempt] = []
        start_time = time.monotonic()

        for attempt in range(self.retry_policy.max_retries + 1):
            attempt_record = RetryAttempt(
                attempt_number=attempt,
                timestamp_ms=(time.monotonic() - start_time) * 1000,
            )

            # Wait before retry (not on first attempt)
            if attempt > 0:
                delay_ms = self.retry_policy.get_delay_ms(attempt - 1)
                time.sleep(delay_ms / 1000)
                attempt_record.timestamp_ms = (time.monotonic() - start_time) * 1000

            try:
                resp = httpx.post(
                    f"{self.acquirer_base_url}/v1/authorizations",
                    json=request.model_dump(),
                    headers={
                        "Idempotency-Key": idem_key,
                        "X-Retry-Attempt": str(attempt),
                        "X-Request-Timeout-Ms": str(int(self.retry_policy.timeout_ms)),
                    },
                    timeout=self.retry_policy.timeout_ms / 1000,
                )

                attempt_record.http_status = resp.status_code

                # Successful response
                if resp.status_code == 200:
                    body = resp.json()
                    attempt_record.response_body = body
                    attempts.append(attempt_record)

                    auth_response = AuthorizationResponse(**body)

                    # Check for hard decline — don't retry
                    if (
                        auth_response.decline_reason
                        and auth_response.decline_reason in HARD_DECLINE_REASONS
                    ):
                        return GatewayResult(
                            success=False,
                            response=auth_response,
                            http_status=resp.status_code,
                            raw_response=body,
                            idempotency_key=idem_key,
                            total_attempts=attempt + 1,
                            attempts=attempts,
                            was_idempotency_replay=resp.headers.get("X-Idempotency-Replayed") == "true",
                            elapsed_ms=(time.monotonic() - start_time) * 1000,
                        )

                    return GatewayResult(
                        success=auth_response.status.value in ("authorized", "pending"),
                        response=auth_response,
                        http_status=resp.status_code,
                        raw_response=body,
                        idempotency_key=idem_key,
                        total_attempts=attempt + 1,
                        attempts=attempts,
                        was_idempotency_replay=resp.headers.get("X-Idempotency-Replayed") == "true",
                        elapsed_ms=(time.monotonic() - start_time) * 1000,
                    )

                # Non-200 response — check if retryable
                attempt_record.error = f"HTTP {resp.status_code}"
                try:
                    attempt_record.response_body = resp.json()
                except Exception:
                    pass
                attempts.append(attempt_record)

                if not self.retry_policy.should_retry(attempt, http_status=resp.status_code):
                    return GatewayResult(
                        success=False,
                        http_status=resp.status_code,
                        raw_response=attempt_record.response_body,
                        idempotency_key=idem_key,
                        total_attempts=attempt + 1,
                        attempts=attempts,
                        final_error=f"Non-retryable HTTP status: {resp.status_code}",
                        elapsed_ms=(time.monotonic() - start_time) * 1000,
                    )

            except httpx.TimeoutException:
                attempt_record.timed_out = True
                attempt_record.error = "timeout"
                attempts.append(attempt_record)

                if not self.retry_policy.should_retry(attempt, http_status=None):
                    return GatewayResult(
                        success=False,
                        idempotency_key=idem_key,
                        total_attempts=attempt + 1,
                        attempts=attempts,
                        final_error="All retries exhausted due to timeouts",
                        elapsed_ms=(time.monotonic() - start_time) * 1000,
                    )

            except httpx.ConnectError:
                attempt_record.error = "connection_error"
                attempts.append(attempt_record)

                if not self.retry_policy.should_retry(attempt, http_status=None):
                    return GatewayResult(
                        success=False,
                        idempotency_key=idem_key,
                        total_attempts=attempt + 1,
                        attempts=attempts,
                        final_error="All retries exhausted due to connection errors",
                        elapsed_ms=(time.monotonic() - start_time) * 1000,
                    )

        # Should not reach here, but safety net
        return GatewayResult(
            success=False,
            idempotency_key=idem_key,
            total_attempts=len(attempts),
            attempts=attempts,
            final_error="Retry loop completed without resolution",
            elapsed_ms=(time.monotonic() - start_time) * 1000,
        )
