"""HTTP client with configurable retry logic — the System Under Test (SUT).

This module implements the payment retry client that would exist in a real payment
gateway. It's the code whose behavior we're testing: when a payment request times
out, does it retry correctly using idempotency keys to prevent double charges?
"""

import asyncio
import time
from dataclasses import dataclass, field

import httpx
from tenacity import (
    RetryError,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)


@dataclass
class RetryConfig:
    """Configuration for the retry client."""

    max_retries: int = 3
    timeout_ms: int = 5000
    backoff_base_ms: int = 1000
    backoff_max_ms: int = 30000
    backoff_multiplier: float = 2.0
    retry_on_soft_decline: bool = True
    retry_on_timeout: bool = True


SOFT_DECLINE_CODES = {"INSUFFICIENT_FUNDS", "PROCESSING_ERROR", "TRY_AGAIN"}
HARD_DECLINE_CODES = {"STOLEN_CARD", "LOST_CARD", "INVALID_CARD", "FRAUD"}


@dataclass
class RetryResult:
    """Result of a payment attempt including retry metadata."""

    response: dict | None = None
    status_code: int = 0
    attempts: int = 0
    retry_timestamps: list[float] = field(default_factory=list)
    last_error: str | None = None
    timed_out: bool = False
    gave_up: bool = False


class PaymentRetryClient:
    """Payment client with configurable retry logic.

    This is the System Under Test (SUT). A real payment gateway would have
    similar logic to handle timeouts and retries with idempotency keys.
    """

    def __init__(self, base_url: str, config: RetryConfig | None = None):
        self.base_url = base_url.rstrip("/")
        self.config = config or RetryConfig()
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self):
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(self.config.timeout_ms / 1000.0),
        )
        return self

    async def __aexit__(self, *args):
        if self._client:
            await self._client.aclose()
            self._client = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            raise RuntimeError("Client not initialized. Use 'async with' context manager.")
        return self._client

    async def submit_payment(self, payload: dict) -> RetryResult:
        """Submit a payment with retry logic.

        Uses the idempotency key from the payload to ensure retries are safe.
        Retries on timeout and soft declines; does not retry hard declines.
        """
        result = RetryResult()

        @retry(
            stop=stop_after_attempt(self.config.max_retries + 1),
            wait=wait_exponential(
                multiplier=self.config.backoff_base_ms / 1000.0,
                max=self.config.backoff_max_ms / 1000.0,
                exp_base=self.config.backoff_multiplier,
            ),
            retry=retry_if_exception_type((httpx.TimeoutException, httpx.ConnectError)),
            reraise=True,
        )
        async def _do_request():
            result.attempts += 1
            result.retry_timestamps.append(time.monotonic())
            try:
                resp = await self.client.post("/v1/payments", json=payload)
                result.status_code = resp.status_code

                if resp.status_code == 429:
                    raise httpx.ConnectError("Rate limited")

                body = resp.json()
                result.response = body

                # Check for soft decline — may be retryable
                if resp.status_code == 200 and body.get("status") == "DECLINED":
                    decline_code = body.get("decline_code", "")
                    if (
                        self.config.retry_on_soft_decline
                        and decline_code in SOFT_DECLINE_CODES
                    ):
                        raise httpx.ConnectError(f"Soft decline: {decline_code}")
                    # Hard decline — do not retry
                    return body

                return body

            except httpx.TimeoutException:
                result.timed_out = True
                result.last_error = "timeout"
                raise

        try:
            response = await _do_request()
            return result
        except RetryError:
            result.gave_up = True
            result.last_error = "max_retries_exceeded"
            return result
        except (httpx.TimeoutException, httpx.ConnectError):
            result.gave_up = True
            return result

    async def submit_payment_no_retry(self, payload: dict) -> RetryResult:
        """Submit a single payment attempt with no retries."""
        result = RetryResult()
        result.attempts = 1
        result.retry_timestamps.append(time.monotonic())
        try:
            resp = await self.client.post("/v1/payments", json=payload)
            result.status_code = resp.status_code
            result.response = resp.json()
        except httpx.TimeoutException:
            result.timed_out = True
            result.last_error = "timeout"
        except httpx.ConnectError as e:
            result.last_error = str(e)
        return result

    async def get_payment(self, payment_id: str) -> dict | None:
        """Fetch a payment by ID."""
        try:
            resp = await self.client.get(f"/v1/payments/{payment_id}")
            if resp.status_code == 200:
                return resp.json()
            return None
        except httpx.TimeoutException:
            return None

    async def submit_concurrent_payments(
        self, payload: dict, count: int
    ) -> list[RetryResult]:
        """Submit multiple concurrent payment requests (same payload)."""
        tasks = [self.submit_payment_no_retry(payload) for _ in range(count)]
        return await asyncio.gather(*tasks)
